# Tech designs

Design docs for the major parts of blender-gpp. Each one states the problem, the options considered, the trade-offs, what was chosen and why, the risks, and how the choice would change at larger scale. Every doc ends with talking points: the questions an interviewer is likely to ask and short answers.

| Doc | Area | AI concepts | Status |
| --- | --- | --- | --- |
| [01 MCP tool layer](01-mcp-tool-layer.md) | How a model drives Blender | Tool design, MCP, tool-call reliability | Implemented |
| [02 Agent orchestration](02-agent-orchestration.md) | How planner, builder, and critic fit together | Multi-agent systems, ReAct, state graphs | Implemented ([#2](https://github.com/mikechea/blender-gpp/issues/2), [#3](https://github.com/mikechea/blender-gpp/issues/3)) |
| [03 Vision feedback loop](03-vision-feedback-loop.md) | Making the render, critique, fix loop converge | Vision-language models, self-correction, verifiers | Implemented ([#3](https://github.com/mikechea/blender-gpp/issues/3), [#4](https://github.com/mikechea/blender-gpp/issues/4)) |
| [04 Evals and observability](04-evals-and-observability.md) | Knowing whether a change helped | LLM-as-judge, CLIP, eval design, tracing | Planned |
| [05 Recipe memory](05-recipe-memory.md) | Learning from past successful runs | RAG, embeddings, few-shot retrieval | Planned |
| [06 Models, cost, and latency](06-models-cost-latency.md) | Which models, and what an asset costs | Model selection, token economics, budgets | In progress ([#5](https://github.com/mikechea/blender-gpp/issues/5)) |
| [07 Serving asset requests](07-serving-asset-requests.md) | Exposing the loop to any MCP client | MCP sampling, long-running tools, scaling, sandboxing | Planned |

Start with 03. It is the hardest problem in the project, and the other docs mostly exist to support it.

## The project in one paragraph

Any MCP client can ask for "a low-poly lighthouse on a rock" and get a `.glb` back. A planner breaks the prompt into named parts. A builder places them in a headless Blender using small typed tools. After every build the scene is rendered from four views. A vision critic scores the render against a fixed rubric and names up to three part-level issues. The builder patches only those, and the loop reverts if a fix makes things worse. It stops when the score is good enough, stops improving, or runs out of budget, and it always exports the best version.

## Related

- `docs/plan.md`: roadmap and the list of decisions
- `docs/adr/`: short records of decisions that are hard to reverse
- `GLOSSARY.md`: the project's vocabulary, which these docs use
