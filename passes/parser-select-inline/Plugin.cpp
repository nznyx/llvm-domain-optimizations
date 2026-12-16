#include "llvm/Analysis/AssumptionCache.h"
#include "llvm/Analysis/BlockFrequencyInfo.h"
#include "llvm/Analysis/InlineCost.h"
#include "llvm/Analysis/LoopInfo.h"
#include "llvm/Analysis/TargetLibraryInfo.h"
#include "llvm/Analysis/TargetTransformInfo.h"
#include "llvm/IR/InstIterator.h"
#include "llvm/Passes/PassBuilder.h"
#include "llvm/Plugins/PassPlugin.h"
#include "llvm/Transforms/IPO/AlwaysInliner.h"
#include "llvm/Support/JSON.h"
#include "llvm/Support/MemoryBuffer.h"
#include "llvm/Support/raw_ostream.h"
#include <cstdlib>

using namespace llvm;
namespace {
constexpr unsigned Budget = 1;

struct Site {
    CallBase *call;
    unsigned id;
    double score;
};

struct SelectInline : PassInfoMixin<SelectInline> {
    PreservedAnalyses run(Module &module, ModuleAnalysisManager &am) {
        if (module.getProfileSummary(false) || module.getProfileSummary(true))
            return PreservedAnalyses::all();
        auto &fam = am.getResult<FunctionAnalysisManagerModuleProxy>(module).getManager();
        auto ac = [&](Function &f) -> AssumptionCache & { return fam.getResult<AssumptionAnalysis>(f); };
        auto lib = [&](Function &f) -> const TargetLibraryInfo & { return fam.getResult<TargetLibraryAnalysis>(f); };
        SmallVector<Site> sites;
        json::Array candidates;
        const char *dump = std::getenv("PARSER_INLINE_DUMP");
        for (auto &fn : module) {
            if (fn.isDeclaration() || fn.hasOptNone() || fn.hasOptSize() || fn.hasFnAttribute(Attribute::Cold))
                continue;
            auto &freq = fam.getResult<BlockFrequencyAnalysis>(fn);
            auto &loops = fam.getResult<LoopAnalysis>(fn);
            for (auto &inst : instructions(fn)) {
                auto *call = dyn_cast<CallBase>(&inst);
                auto *to = call ? call->getCalledFunction() : nullptr;
                if (!to || to == &fn || to->isDeclaration() || to->isInterposable() ||
                    to->hasOptNone() || to->hasFnAttribute(Attribute::Cold) ||
                    to->hasFnAttribute(Attribute::NoInline) || to->hasFnAttribute(Attribute::AlwaysInline) ||
                    call->isNoInline() || call->isMustTailCall() || call->hasFnAttr(Attribute::AlwaysInline))
                    continue;
                auto *bb = call->getParent();
                double rate = double(freq.getBlockFreq(bb).getFrequency()) / freq.getEntryFreq().getFrequency();
                if (rate < 0.01)
                    continue;
                auto cost = getInlineCost(*call, getInlineParams(2000),
                                          fam.getResult<TargetIRAnalysis>(*to), ac, lib);
                if (!cost || cost.isAlways() || cost.getCost() < 75 || cost.getCost() > 2000)
                    continue;
                unsigned id = sites.size();
                unsigned depth = loops.getLoopDepth(bb);
                double score = std::min(rate, 64.0) * (depth ? 2 : 1) / (200 + cost.getCost());
                sites.push_back({call, id, score});
                if (dump)
                    candidates.push_back(json::Object{
                        {"id", id}, {"caller", fn.getName()}, {"callee", to->getName()},
                        {"line", call->getDebugLoc() ? call->getDebugLoc().getLine() : 0},
                        {"depth", depth}, {"rate", rate}, {"cost", cost.getCost()}});
            }
        }
        llvm::stable_sort(sites, [](const Site &a, const Site &b) { return a.score > b.score; });
        unsigned limit = std::min<unsigned>(Budget, sites.size());
        if (dump) {
            std::error_code ec;
            raw_fd_ostream os(dump, ec);
            if (ec)
                report_fatal_error("cannot write inline candidates");
            json::Array best;
            for (auto site : ArrayRef(sites).take_front(limit))
                best.push_back(site.id);
            os << json::Value(json::Object{{"sites", std::move(candidates)}, {"static", std::move(best)}});
            return PreservedAnalyses::all();
        }
        if (auto *path = std::getenv("PARSER_INLINE_PLAN")) {
            auto file = MemoryBuffer::getFile(path);
            if (!file)
                report_fatal_error("cannot read inline plan");
            auto data = json::parse((*file)->getBuffer());
            if (!data)
                report_fatal_error(Twine("invalid inline plan: ") + toString(data.takeError()));
            auto *ids = data->getAsArray();
            if (!ids || ids->size() != limit)
                report_fatal_error("wrong inline budget");
            DenseSet<unsigned> chosen;
            for (auto &value : *ids) {
                auto id = value.getAsInteger();
                if (!id || *id < 0 || uint64_t(*id) >= sites.size() || !chosen.insert(*id).second)
                    report_fatal_error("invalid inline site");
            }
            llvm::erase_if(sites, [&](const Site &s) { return !chosen.contains(s.id); });
        }
        for (auto site : ArrayRef(sites).take_front(limit))
            site.call->addFnAttr(Attribute::AlwaysInline);
        return limit ? PreservedAnalyses::none() : PreservedAnalyses::all();
    }
};
}

extern "C" LLVM_ATTRIBUTE_WEAK PassPluginLibraryInfo llvmGetPassPluginInfo() {
    return {LLVM_PLUGIN_API_VERSION, "ParserSelectInline", "1", [](PassBuilder &pb) {
        pb.registerOptimizerEarlyEPCallback(
            [](ModulePassManager &pm, OptimizationLevel level, ThinOrFullLTOPhase) {
                if (level == OptimizationLevel::O3) {
                    pm.addPass(SelectInline());
                    if (!std::getenv("PARSER_INLINE_DUMP"))
                        pm.addPass(AlwaysInlinerPass());
                }
            });
        pb.registerPipelineParsingCallback(
            [](StringRef name, ModulePassManager &pm, ArrayRef<PassBuilder::PipelineElement>) {
                if (name != "parser-select-inline")
                    return false;
                pm.addPass(SelectInline());
                return true;
            });
    }};
}
