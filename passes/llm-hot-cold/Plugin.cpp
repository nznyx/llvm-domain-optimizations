#include "llvm/Analysis/BlockFrequencyInfo.h"
#include "llvm/Analysis/LoopInfo.h"
#include "llvm/Analysis/ScalarEvolution.h"
#include "llvm/ProfileData/ProfileCommon.h"
#include "llvm/IR/Instructions.h"
#include "llvm/IR/MDBuilder.h"
#include "llvm/Passes/PassBuilder.h"
#include "llvm/Plugins/PassPlugin.h"
#include "llvm/Support/JSON.h"
#include "llvm/Support/MemoryBuffer.h"

using namespace llvm;

namespace {
// Export direct call rates before applying any synthetic profile. Block
// frequencies already include loop backedges and LLVM branch probabilities.
struct StaticCallRates : PassInfoMixin<StaticCallRates> {
    PreservedAnalyses run(Module &module, ModuleAnalysisManager &am) {
        auto &fam = am.getResult<FunctionAnalysisManagerModuleProxy>(module).getManager();
        json::Array edges;
        for (auto &fn : module) {
            if (fn.isDeclaration())
                continue;
            auto &freq = fam.getResult<BlockFrequencyAnalysis>(fn);
            auto &loops = fam.getResult<LoopAnalysis>(fn);
            auto &se = fam.getResult<ScalarEvolutionAnalysis>(fn);
            for (auto &bb : fn) {
                for (auto &inst : bb) {
                    auto *call = dyn_cast<CallBase>(&inst);
                    if (!call)
                        continue;
                    auto *target = dyn_cast<Function>(
                        call->getCalledOperand()->stripPointerCastsAndAliases());
                    if (!target || target->isIntrinsic())
                        continue;
                    double rate = double(freq.getBlockFreq(&bb).getFrequency()) /
                                  freq.getEntryFreq().getFrequency();
                    unsigned depth = 0;
                    for (auto *loop = loops.getLoopFor(&bb); loop; loop = loop->getParentLoop()) {
                        ++depth;
                        auto trips = se.getSmallConstantTripCount(loop);
                        auto *pre = loop->getLoopPreheader();
                        if (!trips || !pre)
                            continue;
                        auto headerFreq = freq.getBlockFreq(loop->getHeader()).getFrequency();
                        if (headerFreq)
                            rate *= double(trips) * freq.getBlockFreq(pre).getFrequency() / headerFreq;
                    }
                    edges.push_back(json::Object{{"caller", fn.getName()},
                                                 {"callee", target->getName()},
                                                 {"local", target->hasLocalLinkage()},
                                                 {"depth", depth}, {"rate", rate}});
                }
            }
        }
        outs() << json::Value(std::move(edges)) << "\n";
        return PreservedAnalyses::all();
    }
};

// Separate opt-in mode: attach predictions before the main inliner.
struct SyntheticProfilePass : PassInfoMixin<SyntheticProfilePass> {
    PreservedAnalyses run(Module &module, ModuleAnalysisManager &) {
        if (module.getProfileSummary(false) || module.getProfileSummary(true))
            report_fatal_error("refusing to overwrite an existing profile");
        const char *path = std::getenv("LLVM_HOT_COLD_PLAN");
        if (!path)
            report_fatal_error("missing LLVM_HOT_COLD_PLAN");
        auto file = MemoryBuffer::getFile(path);
        if (!file)
            report_fatal_error("cannot read synthetic profile");
        auto data = json::parse((*file)->getBuffer());
        if (!data)
            report_fatal_error("invalid synthetic profile: " + Twine(toString(data.takeError())));
        auto *root = data->getAsObject();
        auto *counts = root ? root->getObject("counts") : nullptr;
        auto *weights = root ? root->getObject("true") : nullptr;
        if (!counts || !weights)
            report_fatal_error("expected counts and true maps");
        InstrProfSummaryBuilder summary({ProfileSummaryBuilder::DefaultCutoffs.begin(),
                                         ProfileSummaryBuilder::DefaultCutoffs.end()});
        unsigned branchId = 0;
        MDBuilder md(module.getContext());
        for (auto &fn : module) {
            if (fn.isDeclaration())
                continue;
            if (counts->get(fn.getName())) {
                auto count = counts->getInteger(fn.getName());
                if (!count || *count < 0 || *count > UINT32_MAX || fn.getEntryCount())
                    report_fatal_error("invalid or conflicting function entry count");
                fn.setEntryCount(*count);
                summary.addEntryCount(*count);
                counts->erase(fn.getName());
            }
            for (auto &bb : fn) {
                auto *br = dyn_cast<CondBrInst>(bb.getTerminator());
                if (!br || br->getMetadata(LLVMContext::MD_prof))
                    continue;
                auto id = std::to_string(branchId++);
                if (!weights->get(id))
                    continue;
                auto weight = weights->getInteger(id);
                if (!weight || *weight < 0 || *weight > 10000)
                    report_fatal_error("invalid branch probability");
                br->setMetadata(LLVMContext::MD_prof, md.createBranchWeights(*weight, 10000 - *weight));
                weights->erase(id);
            }
        }
        if (!counts->empty() || !weights->empty())
            report_fatal_error("unknown function or branch in synthetic profile");
        if (auto info = summary.getSummary(); info->getMaxFunctionCount())
            module.setProfileSummary(info->getMD(module.getContext()), ProfileSummary::PSK_Instr);
        return PreservedAnalyses::none();
    }
};

struct HotColdPass : PassInfoMixin<HotColdPass> {
    bool inspect;
    explicit HotColdPass(bool inspect) : inspect(inspect) {}

    PreservedAnalyses run(Module &module, ModuleAnalysisManager &) {
        json::Array functions;
        StringMap<StringRef> decisions;
        std::unique_ptr<MemoryBuffer> plan;
        if (!inspect) {
            const char *path = std::getenv("LLVM_HOT_COLD_PLAN");
            if (!path)
                report_fatal_error("missing LLVM_HOT_COLD_PLAN");
            auto file = MemoryBuffer::getFile(path);
            if (!file)
                report_fatal_error("cannot read hot/cold plan");
            plan = std::move(*file);
            SmallVector<StringRef> lines;
            plan->getBuffer().split(lines, '\n', -1, false);
            for (auto line : lines) {
                auto [id, edge] = line.split(' ');
                if ((edge != "true" && edge != "false") || !decisions.try_emplace(id, edge).second)
                    report_fatal_error("invalid hot/cold plan");
            }
        }
        unsigned next = 0;
        bool changed = false;
        for (auto &function : module) {
            json::Array branches;
            for (auto &block : function) {
                auto *branch = dyn_cast<CondBrInst>(block.getTerminator());
                if (!branch || branch->getMetadata(LLVMContext::MD_prof))
                    continue;
                auto id = std::to_string(next++);
                if (inspect) {
                    std::string label;
                    raw_string_ostream os(label);
                    block.printAsOperand(os, false);
                    branches.push_back(json::Object{{"id", id}, {"block", label}});
                } else if (auto it = decisions.find(id); it != decisions.end()) {
                    bool coldTrue = it->second == "true";
                    MDBuilder md(module.getContext());
                    branch->setMetadata(LLVMContext::MD_prof, md.createBranchWeights(
                        coldTrue ? 1 : 100, coldTrue ? 100 : 1));
                    decisions.erase(it);
                    changed = true;
                }
            }
            if (inspect) {
                json::Array calls;
                for (auto &block : function) {
                    for (auto &inst : block) {
                        auto *call = dyn_cast<CallBase>(&inst);
                        if (!call)
                            continue;
                        auto *callee = dyn_cast<Function>(
                            call->getCalledOperand()->stripPointerCastsAndAliases());
                        if (callee && callee->isIntrinsic())
                            continue;
                        std::string site;
                        raw_string_ostream siteOS(site);
                        block.printAsOperand(siteOS, false);
                        siteOS << "  ";
                        inst.print(siteOS);
                        calls.push_back(json::Object{
                            {"callee", callee ? json::Value(callee->getName()) : json::Value(nullptr)},
                            {"site", site}});
                    }
                }
                std::string ir;
                raw_string_ostream os(ir);
                function.print(os);
                functions.push_back(json::Object{{"name", function.getName()}, {"ir", ir},
                    {"calls", std::move(calls)}, {"branches", std::move(branches)}});
            }
        }
        if (!decisions.empty())
            report_fatal_error("unknown branch in hot/cold plan");
        if (inspect)
            outs() << json::Value(std::move(functions)) << "\n";
        return changed ? PreservedAnalyses::none() : PreservedAnalyses::all();
    }
};
}

extern "C" LLVM_ATTRIBUTE_WEAK PassPluginLibraryInfo llvmGetPassPluginInfo() {
    return {LLVM_PLUGIN_API_VERSION, "LLMHotCold", "1", [](PassBuilder &builder) {
        builder.registerPipelineParsingCallback([](StringRef name, ModulePassManager &pm,
                                                    ArrayRef<PassBuilder::PipelineElement>) {
            if (name == "llm-static-call-rates") {
                pm.addPass(StaticCallRates());
                return true;
            }
            if (name == "llm-synthetic-profile") {
                pm.addPass(SyntheticProfilePass());
                return true;
            }
            if (name != "llm-hot-cold" && name != "llm-hot-cold-inspect")
                return false;
            pm.addPass(HotColdPass(name.ends_with("-inspect")));
            return true;
        });
    }};
}
