#include "llvm/Analysis/BranchProbabilityInfo.h"
#include "llvm/IR/IRBuilder.h"
#include "llvm/IR/MDBuilder.h"
#include "llvm/Passes/PassBuilder.h"
#include "llvm/Plugins/PassPlugin.h"
#include <cstdlib>

using namespace llvm;

namespace {
struct StateSpecialize : PassInfoMixin<StateSpecialize> {
    PreservedAnalyses run(Module &module, ModuleAnalysisManager &am) {
        const char *name = std::getenv("STATE_FUNCTION");
        const char *choice = std::getenv("STATE_CASE");
        if (!name || !choice)
            report_fatal_error("expected STATE_FUNCTION and STATE_CASE");
        auto *fn = module.getFunction(name);
        if (!fn || fn->isDeclaration() || fn->hasOptNone())
            report_fatal_error("missing or unavailable state function");
        SwitchInst *sw = nullptr;
        for (auto &bb : *fn)
            if (auto *s = dyn_cast<SwitchInst>(bb.getTerminator());
                s && (!sw || s->getNumCases() > sw->getNumCases()))
                sw = s;
        if (!sw || sw->getNumCases() < 4 || sw->getMetadata(LLVMContext::MD_prof) ||
            sw->getMetadata(LLVMContext::MD_loop) || sw->getCondition()->getType()->getIntegerBitWidth() > 64)
            report_fatal_error("no eligible unprofiled switch");
        auto best = sw->case_begin();
        if (StringRef(choice) == "auto") {
            auto &fam = am.getResult<FunctionAnalysisManagerModuleProxy>(module).getManager();
            auto &bpi = fam.getResult<BranchProbabilityAnalysis>(*fn);
            auto rate = [&](auto it) {
                return bpi.getEdgeProbability(sw->getParent(), it->getSuccessorIndex());
            };
            for (auto it = sw->case_begin(); it != sw->case_end(); ++it)
                if (rate(it) > rate(best))
                    best = it;
        } else {
            int64_t value;
            if (StringRef(choice).getAsInteger(10, value))
                report_fatal_error("invalid case number");
            while (best != sw->case_end() && best->getCaseValue()->getSExtValue() != value)
                ++best;
            if (best == sw->case_end())
                report_fatal_error("unknown switch case");
        }
        unsigned weight = 99;
        if (const char *p = std::getenv("STATE_PERCENT"))
            if (StringRef(p).getAsInteger(10, weight) || !weight || weight >= 100)
                report_fatal_error("invalid percentage");
        auto *key = best->getCaseValue();
        auto *dest = best->getCaseSuccessor();
        auto *head = sw->getParent();
        errs() << "state-specialize case " << key->getSExtValue() << "\n";
        // Split first so PHIs for all original edges now name the fallback.
        auto *rest = head->splitBasicBlock(sw->getIterator(), "state.fallback");
        for (auto &phi : dest->phis())
            phi.setIncomingBlock(phi.getBasicBlockIndex(rest), head);
        sw->removeCase(best);
        auto *old = head->getTerminator();
        IRBuilder<> builder(old);
        builder.SetCurrentDebugLocation(sw->getDebugLoc());
        auto *test = builder.CreateICmpEQ(sw->getCondition(), key);
        builder.CreateCondBr(test, dest, rest, MDBuilder(module.getContext()).createBranchWeights(weight, 100 - weight));
        old->eraseFromParent();
        return PreservedAnalyses::none();
    }
};
}

extern "C" LLVM_ATTRIBUTE_WEAK PassPluginLibraryInfo llvmGetPassPluginInfo() {
    return {LLVM_PLUGIN_API_VERSION, "StateSpecialize", "1", [](PassBuilder &pb) {
        pb.registerPipelineParsingCallback(
            [](StringRef name, ModulePassManager &pm, ArrayRef<PassBuilder::PipelineElement>) {
                if (name != "state-specialize")
                    return false;
                pm.addPass(StateSpecialize());
                return true;
            });
    }};
}
