#include "llvm/ADT/StringSwitch.h"
#include "llvm/Analysis/BlockFrequencyInfo.h"
#include "llvm/Analysis/ConstantFolding.h"
#include "llvm/IR/Operator.h"
#include "llvm/IR/DebugInfoMetadata.h"
#include "llvm/IR/InstIterator.h"
#include "llvm/IR/MDBuilder.h"
#include "llvm/Passes/PassBuilder.h"
#include "llvm/Plugins/PassPlugin.h"
#include "llvm/Transforms/Utils/CallPromotionUtils.h"
#include "llvm/Support/JSON.h"
#include <cstdlib>

using namespace llvm;
namespace {
struct Site {
    CallInst *call;
    Function *target;
    double rate;
};

// Only compare a vptr when the selected slot is provably the target.
// Restrict the fast path to adjacent, single-use loads so that moving
// the function pointer load into the fallback cannot cross another access.
bool promoteVPtr(Site &site, ArrayRef<Constant *> points, MDNode *weights) {
    auto *slot = dyn_cast<LoadInst>(site.call->getCalledOperand());
    if (!slot || !slot->isSimple() || !slot->hasOneUse() || slot->getNextNode() != site.call)
        return false;
    auto &dl = site.call->getModule()->getDataLayout();
    Value *addr = slot->getPointerOperand();
    APInt offset(dl.getIndexTypeSizeInBits(addr->getType()), 0);
    if (auto *gep = dyn_cast<GetElementPtrInst>(addr)) {
        if (!gep->accumulateConstantOffset(dl, offset))
            return false;
        addr = gep->getPointerOperand();
    }
    auto *vptr = dyn_cast<LoadInst>(addr);
    if (!vptr || !vptr->isSimple() || vptr->getParent() != site.call->getParent())
        return false;
    for (auto *point : points) {
        if (point->getType() != vptr->getType() ||
            ConstantFoldLoadFromConstPtr(point, slot->getType(), offset, dl) != site.target)
            continue;
        promoteCallWithVTableCmp(*site.call, vptr, site.target, {point}, weights);
        slot->moveBefore(site.call->getIterator());
        return true;
    }
    return false;
}

struct GuardedCallback : PassInfoMixin<GuardedCallback> {
    enum Mode { Slot, Inspect, VTable, LoopVTable, Cold, Invalid };
    Mode mode;
    explicit GuardedCallback(Mode mode) : mode(mode) {}

    PreservedAnalyses run(Module &module, ModuleAnalysisManager &am) {
        auto &fam = am.getResult<FunctionAnalysisManagerModuleProxy>(module).getManager();
        SmallVector<Site> sites;
        SmallVector<Constant *> points;
        if (mode == VTable || mode == LoopVTable) {
            SmallPtrSet<Constant *, 16> seen;
            for (auto &fn : module)
                for (auto &inst : instructions(fn)) {
                    auto *store = dyn_cast<StoreInst>(&inst);
                    if (!store)
                        continue;
                    auto *point = dyn_cast<ConstantExpr>(store->getValueOperand());
                    if (!point || point->getOpcode() != Instruction::GetElementPtr)
                        continue;
                    auto *table = dyn_cast<GlobalVariable>(point->getOperand(0));
                    if (table && table->getName().starts_with("_ZTV") && table->isConstant() &&
                        table->isDSOLocal() && table->hasDefinitiveInitializer() && seen.insert(point).second) {
                        // An inrange GEP can restrict comparisons with unrelated pointers.
                        auto &dl = module.getDataLayout();
                        APInt off(dl.getIndexTypeSizeInBits(point->getType()), 0);
                        if (cast<GEPOperator>(point)->accumulateConstantOffset(dl, off) &&
                            off.ult(dl.getTypeAllocSize(table->getValueType()).getFixedValue()))
                            points.push_back(ConstantExpr::getGetElementPtr(
                                Type::getInt8Ty(module.getContext()), table,
                                ConstantInt::get(module.getContext(), off)));
                    }
                }
        }
        json::Array rows;
        for (auto &fn : module) {
            if (fn.isDeclaration() || !fn.getSubprogram() || fn.hasOptNone())
                continue;
            auto &freq = fam.getResult<BlockFrequencyAnalysis>(fn);
            for (auto &inst : instructions(fn)) {
                auto *call = dyn_cast<CallInst>(&inst);
                if (!call || !call->isIndirectCall() || !call->getType()->isVoidTy() ||
                    call->isMustTailCall() || call->isConvergent() || call->hasOperandBundles() ||
                    call->getMetadata(LLVMContext::MD_prof))
                    continue;
                auto *decl = dyn_cast_or_null<DISubprogram>(call->getMetadata("call_target"));
                if (!decl || !decl->getName().starts_with("on_"))
                    continue;
                // Names only suggest a target. Always retain a runtime identity check.
                Function *match = nullptr;
                for (auto &to : module) {
                    if (to.isDeclaration() || !to.getSubprogram() || !to.hasAddressTaken() ||
                        to.getSubprogram()->getName() != decl->getName() ||
                        to.getFunctionType() != call->getFunctionType() ||
                        to.getCallingConv() != call->getCallingConv() ||
                        to.getType() != call->getCalledOperand()->getType() ||
                        !isLegalToPromote(*call, &to))
                        continue;
                    if (match) {
                        match = nullptr;
                        break;
                    }
                    match = &to;
                }
                double rate = double(freq.getBlockFreq(call->getParent()).getFrequency()) /
                              freq.getEntryFreq().getFrequency();
                if (mode == Inspect)
                    rows.push_back(json::Object{{"caller", fn.getSubprogram()->getName()},
                                                {"method", decl->getName()}, {"rate", rate},
                                                {"available", match != nullptr}});
                sites.push_back({call, match, rate});
            }
        }
        if (mode == Inspect) {
            outs() << json::Value(std::move(rows)) << "\n";
            return PreservedAnalyses::all();
        }
        const char *plan = std::getenv("GUARDED_CALLBACK_IDS");
        if (!plan)
            report_fatal_error("missing GUARDED_CALLBACK_IDS");
        SmallVector<StringRef> ids;
        StringRef(plan).split(ids, ',', -1, false);
        SmallDenseSet<unsigned, 8> seen;
        MDBuilder md(module.getContext());
        for (auto id : ids) {
            unsigned i;
            if (id.getAsInteger(10, i) || i >= sites.size() || !seen.insert(i).second || !sites[i].target)
                report_fatal_error("unavailable or invalid callback");
            auto &site = sites[i];
            auto *weights = md.createBranchWeights(mode == Cold ? 2000 : 100, 1);
            bool useTable = mode == VTable || (mode == LoopVTable && site.rate > 1.0);
            if (!useTable || !promoteVPtr(site, points, weights))
                promoteCallWithIfThenElse(*site.call, site.target, weights);
        }
        return ids.empty() ? PreservedAnalyses::all() : PreservedAnalyses::none();
    }
};
}

extern "C" LLVM_ATTRIBUTE_WEAK PassPluginLibraryInfo llvmGetPassPluginInfo() {
    return {LLVM_PLUGIN_API_VERSION, "GuardedCallback", "1", [](PassBuilder &pb) {
        pb.registerPipelineParsingCallback(
            [](StringRef name, ModulePassManager &pm, ArrayRef<PassBuilder::PipelineElement>) {
                auto mode = StringSwitch<GuardedCallback::Mode>(name)
                    .Case("guarded-callback", GuardedCallback::Slot)
                    .Case("guarded-callback-inspect", GuardedCallback::Inspect)
                    .Case("guarded-callback-vtable", GuardedCallback::VTable)
                    .Case("guarded-callback-loop-vtable", GuardedCallback::LoopVTable)
                    .Case("guarded-callback-cold", GuardedCallback::Cold)
                    .Default(GuardedCallback::Invalid);
                if (mode == GuardedCallback::Invalid)
                    return false;
                pm.addPass(GuardedCallback(mode));
                return true;
            });
    }};
}
