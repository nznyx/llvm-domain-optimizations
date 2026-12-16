#include "llvm/IR/IRBuilder.h"
#include "llvm/Passes/PassBuilder.h"
#include "llvm/Plugins/PassPlugin.h"
#include "llvm/Transforms/Utils/Cloning.h"
#include "llvm/Transforms/Utils/SSAUpdater.h"
#include <cstdlib>

using namespace llvm;

namespace {
// Only a final simple store can justify skipping the load.
ConstantInt *stored(BasicBlock *bb, LoadInst *load) {
    auto *br = dyn_cast<UncondBrInst>(bb->getTerminator());
    if (!br)
        return nullptr;
    auto *s = dyn_cast_or_null<StoreInst>(br->getPrevNode());
    if (!s || !s->isSimple() || s->getPointerOperand() != load->getPointerOperand() ||
        s->getValueOperand()->getType() != load->getType())
        return nullptr;
    return dyn_cast<ConstantInt>(s->getValueOperand());
}

struct StateChain : PassInfoMixin<StateChain> {
    PreservedAnalyses run(Module &m, ModuleAnalysisManager &) {
        auto *name = std::getenv("STATE_FUNCTION");
        auto *choice = std::getenv("STATE_CASE");
        auto *fn = name ? m.getFunction(name) : nullptr;
        if (!fn || !choice || fn->hasOptNone())
            report_fatal_error("expected STATE_FUNCTION and STATE_CASE");
        SwitchInst *sw = nullptr;
        for (auto &bb : *fn)
            if (auto *s = dyn_cast<SwitchInst>(bb.getTerminator());
                s && (!sw || s->getNumCases() > sw->getNumCases()))
                sw = s;
        if (!sw)
            return PreservedAnalyses::all();
        auto *head = sw->getParent();
        auto *load = dyn_cast<LoadInst>(sw->getCondition());
        auto *latch = sw->getDefaultDest();
        auto *br = dyn_cast<CondBrInst>(latch->getTerminator());
        if (!load || !load->isSimple() || load->getType()->getIntegerBitWidth() > 64 ||
            head->getFirstNonPHIIt() != load->getIterator() || load->getNextNode() != sw ||
            !br || br->getSuccessor(0) != head ||
            br->getSuccessor(1) == head || br->getSuccessor(1) == latch)
            return PreservedAnalyses::all();
        auto *exit = br->getSuccessor(1);
        for (auto &i : *latch) {
            if (!isa<PHINode, ICmpInst, BinaryOperator, CondBrInst>(i))
                return PreservedAnalyses::all();
            for (auto *u : i.users()) {
                auto *user = cast<Instruction>(u);
                if (user->getParent() != latch && !isa<PHINode>(user))
                    return PreservedAnalyses::all();
                if (auto *p = dyn_cast<PHINode>(user))
                    for (unsigned j = 0; j < p->getNumIncomingValues(); ++j)
                        if (p->getIncomingValue(j) == &i && p->getIncomingBlock(j) != latch)
                            return PreservedAnalyses::all();
            }
        }
        for (auto &p : head->phis()) {
            if (load->getPointerOperand() == &p)
                return PreservedAnalyses::all();
            auto *v = dyn_cast<PHINode>(p.getIncomingValueForBlock(latch));
            if (!v || v->getParent() != latch)
                return PreservedAnalyses::all();
        }
        int64_t value = 0;
        bool automatic = StringRef(choice) == "auto";
        if (!automatic && StringRef(choice).getAsInteger(10, value))
            report_fatal_error("bad state");
        ConstantInt *key = nullptr;
        BasicBlock *dest = nullptr;
        SmallVector<BasicBlock *> paths;
        for (auto c : sw->cases()) {
            if (!automatic && c.getCaseValue()->getSExtValue() != value)
                continue;
            SmallVector<BasicBlock *> group;
            for (auto *p : predecessors(latch))
                if (stored(p, load) == c.getCaseValue())
                    group.push_back(p);
            if (!automatic || group.size() > paths.size()) {
                paths = std::move(group);
                key = c.getCaseValue();
                dest = c.getCaseSuccessor();
            }
        }
        if (!key || dest == head || dest == latch || dest == exit)
            return PreservedAnalyses::all();
        // A merged path may overwrite the prediction. Recheck after the loop test.
        bool guard = paths.empty();
        if (guard)
            for (auto *p : predecessors(latch)) {
                auto *jump = dyn_cast<UncondBrInst>(p->getTerminator());
                if (jump && !stored(p, load) &&
                    llvm::any_of(predecessors(p), [&](auto *q) { return stored(q, load) == key; }))
                    paths.push_back(p);
            }
        if (paths.empty())
            return PreservedAnalyses::all();
        errs() << "state-chain case " << key->getSExtValue() << " paths " << paths.size()
               << " guard " << guard << "\n";
        ValueToValueMapTy vm;
        auto *copy = CloneBasicBlock(latch, vm, ".chain", fn);
        for (auto &i : *copy)
            RemapInstruction(&i, vm, RF_IgnoreMissingLocals | RF_NoModuleLevelChanges);
        auto mapped = [&](Value *v) -> Value * { return vm.count(v) ? static_cast<Value *>(vm.lookup(v)) : v; };
        for (auto &phi : exit->phis())
            phi.addIncoming(mapped(phi.getIncomingValueForBlock(latch)), copy);
        for (auto &phi : copy->phis())
            for (int j = phi.getNumIncomingValues()-1; j >= 0; --j)
                if (!llvm::is_contained(paths, phi.getIncomingBlock(j)))
                    phi.removeIncomingValue(j, false);
        for (auto *p : paths) {
            p->getTerminator()->setSuccessor(0, copy);
            for (auto &phi : latch->phis())
                phi.removeIncomingValue(p, false);
        }
        auto *fast = BasicBlock::Create(m.getContext(), "state.fast", fn, dest);
        auto *jump = copy->getTerminator();
        jump->setMetadata(LLVMContext::MD_loop, nullptr);
        jump->setSuccessor(0, fast);
        IRBuilder<> b(fast);
        if (guard) {
            auto *actual = b.CreateAlignedLoad(load->getType(), load->getPointerOperand(), load->getAlign());
            b.CreateCondBr(b.CreateICmpEQ(actual, key), dest, head);
            for (auto &p : head->phis())
                p.addIncoming(mapped(p.getIncomingValueForBlock(latch)), fast);
        } else {
            b.CreateBr(dest);
        }
        for (auto &p : dest->phis())
            p.addIncoming(p.getIncomingValueForBlock(head), fast);
        // The new bypass supplies the next cursor and known state on just this edge.
        auto repair = [&](Instruction &i, Value *alt) {
            SSAUpdater updater;
            updater.Initialize(i.getType(), "state.merge");
            updater.AddAvailableValue(head, &i);
            updater.AddAvailableValue(fast, alt);
            SmallVector<Use *> uses;
            for (auto &u : i.uses())
                if (cast<Instruction>(u.getUser())->getParent() != head)
                    uses.push_back(&u);
            for (Use *u : uses)
                updater.RewriteUse(*u);
        };
        for (auto &p : head->phis())
            repair(p, mapped(p.getIncomingValueForBlock(latch)));
        repair(*load, key);
        return PreservedAnalyses::none();
    }
};
}

extern "C" LLVM_ATTRIBUTE_WEAK PassPluginLibraryInfo llvmGetPassPluginInfo() {
    return {LLVM_PLUGIN_API_VERSION, "StateChain", "1", [](PassBuilder &pb) {
        pb.registerPipelineParsingCallback(
            [](StringRef name, ModulePassManager &pm, ArrayRef<PassBuilder::PipelineElement>) {
                if (name != "state-chain")
                    return false;
                pm.addPass(StateChain());
                return true;
            });
    }};
}
