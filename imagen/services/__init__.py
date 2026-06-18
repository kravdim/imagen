"""Services layer: external integrations (Ollama, prompt polishing).

In etapa 5 we add:
- OllamaClient: async HTTP client to Ollama /api/generate endpoint
- PromptPolisher: takes a short user prompt, returns a polished version
  (adds style/lighting/composition details for image generation)
- should_polish(): heuristic decision based on prompt length/word count
"""

from __future__ import annotations
