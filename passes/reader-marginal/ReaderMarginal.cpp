// Чтение поля и его проверка обозначают контекст разбора входа.
// Рядом с ним повышаем бюджет частых вызовов, которые штатная оценка
// LLVM оставила бы отдельными. Частота блока берётся из статического анализа.

#include "llvm/Analysis/AssumptionCache.h"
#include "llvm/Analysis/BlockFrequencyInfo.h"
#include "llvm/Analysis/InlineCost.h"
#include "llvm/Analysis/ValueTracking.h"
#include "llvm/Analysis/TargetLibraryInfo.h"
#include "llvm/Analysis/TargetTransformInfo.h"
#include "llvm/IR/InstIterator.h"
#include "llvm/Passes/PassBuilder.h"
#include "llvm/Plugins/PassPlugin.h"
#include "llvm/Transforms/IPO/AlwaysInliner.h"

using namespace llvm;

namespace {

struct CallEdge {
    CallBase *call;
    Function *callee;
    double frequency;
};

using CallGraph = MapVector<Function *, SmallVector<CallEdge>>;

// Короткие преобразования между загрузкой байта и проверкой встречаются,
// например, когда байт расширили до int или взяли из него несколько бит.
bool readsToken(Function &function) {
    for (Instruction &inst : instructions(function)) {
        auto *load = dyn_cast<LoadInst>(&inst);
        if (!load || !load->isSimple() || !load->getType()->isIntegerTy() ||
            load->getType()->getIntegerBitWidth() > 32)
            continue;
        auto *pointer = load->getPointerOperand()->stripPointerCasts();
        if (isa<AllocaInst, GlobalValue>(getUnderlyingObject(pointer)))
            continue;
        for (User *use : load->users()) {
            if (isa<ICmpInst, SwitchInst>(use))
                return true;
            if (isa<CastInst, BinaryOperator>(use))
                for (User *next : use->users())
                    if (isa<ICmpInst, SwitchInst, GetElementPtrInst>(next))
                        return true;
        }
    }
    return false;
}

// Чтение, выделение узла и обновление курсора часто живут в разных функциях.
// Добавляем вызывающих и вызываемых по достаточно частым рёбрам.
// Частота 1 означает один визит в блок на один вход в функцию.
DenseSet<Function *> nearbyFunctions(const CallGraph &graph) {
    DenseSet<Function *> nearby;
    for (const auto &[function, edges] : graph)
        if (readsToken(*function))
            nearby.insert(function);

    for (unsigned step = 0; step < 3; ++step) {
        auto next = nearby;
        for (const auto &[caller, edges] : graph) {
            for (const auto &[call, callee, frequency] : edges) {
                if (nearby.contains(caller) && frequency >= 0.25)
                    next.insert(callee);
                if (nearby.contains(callee) && frequency >= 0.5)
                    next.insert(caller);
            }
        }
        nearby = std::move(next);
    }
    return nearby;
}

class ReaderMarginal : public PassInfoMixin<ReaderMarginal> {
public:
    PreservedAnalyses run(Module &module, ModuleAnalysisManager &analyses) {
        if (module.getProfileSummary(false) || module.getProfileSummary(true))
            return PreservedAnalyses::all();

        auto &functions = analyses.getResult<FunctionAnalysisManagerModuleProxy>(module).getManager();
        CallGraph graph;
        for (Function &function : module) {
            if (function.isDeclaration() || function.hasOptNone())
                continue;
            auto &frequencies = functions.getResult<BlockFrequencyAnalysis>(function);
            auto &edges = graph[&function];
            for (Instruction &inst : instructions(function)) {
                auto *call = dyn_cast<CallBase>(&inst);
                auto *callee = call ? call->getCalledFunction() : nullptr;
                if (!callee || callee == &function || callee->isDeclaration() || callee->hasOptNone())
                    continue;
                double visits = frequencies.getBlockFreq(call->getParent()).getFrequency();
                edges.push_back({call, callee, visits / frequencies.getEntryFreq().getFrequency()});
            }
        }

        auto nearby = nearbyFunctions(graph);
        auto assumptions = [&](Function &f) -> AssumptionCache & {
            return functions.getResult<AssumptionAnalysis>(f);
        };
        auto library = [&](Function &f) -> const TargetLibraryInfo & {
            return functions.getResult<TargetLibraryAnalysis>(f);
        };

        const auto ordinaryBudget = getInlineParamsFromOptLevel(3);
        bool changed = false;
        for (auto &[caller, edges] : graph) {
            if (!nearby.contains(caller))
                continue;
            for (auto [call, callee, rate] : edges) {
                if (call->isNoInline() || call->hasFnAttr(Attribute::AlwaysInline) ||
                    call->isMustTailCall() || callee->isInterposable() ||
                    callee->hasFnAttribute(Attribute::NoInline) ||
                    callee->hasFnAttribute(Attribute::AlwaysInline))
                    continue;

                if (rate < 1.0 / 8 || (!nearby.contains(callee) && rate < 1))
                    continue;

                auto &target = functions.getResult<TargetIRAnalysis>(*callee);

                auto ordinaryCost = getInlineCost(*call, ordinaryBudget, target, assumptions, library);
                if (ordinaryCost || ordinaryCost.isNever())
                    continue;
                auto cost = getInlineCost(*call, getInlineParams(3000), target, assumptions, library);
                if (cost && !cost.isAlways()) {
                    call->addFnAttr(Attribute::AlwaysInline);
                    changed = true;
                }
            }
        }
        return changed ? PreservedAnalyses::none() : PreservedAnalyses::all();
    }
};

} // namespace

extern "C" LLVM_ATTRIBUTE_WEAK PassPluginLibraryInfo llvmGetPassPluginInfo() {
    return {LLVM_PLUGIN_API_VERSION, "ReaderMarginal", "1", [](PassBuilder &builder) {
        builder.registerPipelineEarlySimplificationEPCallback(
            [](ModulePassManager &passes, OptimizationLevel level, ThinOrFullLTOPhase) {
                if (level == OptimizationLevel::O3)
                    passes.addPass(ReaderMarginal());
            });
        builder.registerOptimizerEarlyEPCallback(
            [](ModulePassManager &passes, OptimizationLevel level, ThinOrFullLTOPhase) {
                if (level == OptimizationLevel::O3) {
                    passes.addPass(ReaderMarginal());
                    passes.addPass(AlwaysInlinerPass());
                }
            });
        builder.registerPipelineParsingCallback(
            [](StringRef name, ModulePassManager &passes, ArrayRef<PassBuilder::PipelineElement>) {
                if (name != "reader-marginal")
                    return false;
                passes.addPass(ReaderMarginal());
                return true;
            });
    }};
}
