"""SigLIP 2 multilingual vision-language embedding engine (Swedish & English)."""
from __future__ import annotations

import os
import threading
from typing import Sequence

import numpy as np
import torch
from PIL import Image
from transformers import AutoModel, AutoProcessor

from config import MODEL_ID

os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")


def _extract_features(output) -> torch.Tensor:
    if isinstance(output, torch.Tensor):
        return output
    if hasattr(output, "pooler_output") and output.pooler_output is not None:
        return output.pooler_output
    if hasattr(output, "image_embeds") and output.image_embeds is not None:
        return output.image_embeds
    if hasattr(output, "text_embeds") and output.text_embeds is not None:
        return output.text_embeds
    return output[0]


class EmbeddingEngine:
    """Lazy-loaded GPU-accelerated SigLIP 2 encoder."""

    def __init__(self, model_id: str = MODEL_ID) -> None:
        self.model_id = model_id
        self._lock = threading.Lock()
        self._model = None
        self._processor = None
        self._device: str = (
            "cuda"
            if torch.cuda.is_available()
            else ("mps" if getattr(torch.backends, "mps", None) and torch.backends.mps.is_available() else "cpu")
        )
        self._dtype = torch.bfloat16 if self._device == "cuda" else (torch.float16 if self._device == "mps" else torch.float32)
        self._logit_scale: float = 115.0
        self._logit_bias: float = -12.0
        self._loading = False
        self._load_error: str | None = None
        self._ss_pos_vecs: np.ndarray | None = None
        self._ss_neg_vecs: np.ndarray | None = None

    @property
    def is_loaded(self) -> bool:
        return self._model is not None

    @property
    def is_loading(self) -> bool:
        return self._loading

    @property
    def load_error(self) -> str | None:
        return self._load_error

    @property
    def device_name(self) -> str:
        if self._device == "cuda" and torch.cuda.is_available():
            return torch.cuda.get_device_name(0)
        if self._device == "mps":
            return "Apple Silicon (MPS)"
        return "CPU"

    @property
    def logit_scale(self) -> float:
        return self._logit_scale

    @property
    def logit_bias(self) -> float:
        return self._logit_bias

    def ensure_loaded(self) -> None:
        if self._model is not None:
            return
        with self._lock:
            if self._model is not None:
                return
            self._loading = True
            self._load_error = None
            try:
                processor = AutoProcessor.from_pretrained(self.model_id)
                model = AutoModel.from_pretrained(
                    self.model_id, dtype=self._dtype
                ).to(self._device)
                model.eval()

                if hasattr(model, "logit_scale"):
                    self._logit_scale = float(model.logit_scale.detach().float().exp().item())
                if hasattr(model, "logit_bias"):
                    self._logit_bias = float(model.logit_bias.detach().float().item())

                self._processor = processor
                self._model = model
            except Exception as exc:
                self._load_error = str(exc)
                raise
            finally:
                self._loading = False

    def encode_images(self, images: Sequence[Image.Image]) -> np.ndarray:
        """Encode a batch of RGB PIL images into L2-normalized float16 vectors."""
        self.ensure_loaded()
        with self._lock, torch.inference_mode():
            inputs = self._processor(images=list(images), return_tensors="pt")
            inputs = {
                k: v.to(self._device, dtype=self._dtype if v.is_floating_point() else None)
                for k, v in inputs.items()
            }
            out = self._model.get_image_features(**inputs)
            feats = _extract_features(out).float()
            feats = feats / feats.norm(dim=-1, keepdim=True).clamp(min=1e-6)
            return feats.cpu().numpy().astype(np.float16)

    def encode_text(self, query: str) -> np.ndarray:
        """Encode a Swedish or English text query into a normalized float32 vector.

        SigLIP 2 is trained on lowercase text with max_length=64 padding.
        Using a small prompt ensemble stabilizes single-word Swedish queries
        (e.g. 'hundar', 'julbilder') while preserving exact phrases.
        """
        self.ensure_loaded()
        q = " ".join(query.strip().lower().split())
        if not q:
            raise ValueError("Empty query")

        # Short 1-3 word queries benefit from light contextual templates;
        # longer descriptive sentences work best as-is + bare form.
        word_count = len(q.split())
        if word_count <= 3:
            prompts = [
                q,
                f"en bild på {q}",
                f"ett foto av {q}",
                f"a photo of {q}",
            ]
        else:
            prompts = [q, f"ett foto av {q}"]

        with self._lock, torch.inference_mode():
            inputs = self._processor(
                text=prompts,
                padding="max_length",
                max_length=64,
                truncation=True,
                return_tensors="pt",
            )
            inputs = {k: v.to(self._device) for k, v in inputs.items()}
            out = self._model.get_text_features(**inputs)
            feats = _extract_features(out).float()
            feats = feats / feats.norm(dim=-1, keepdim=True).clamp(min=1e-6)
            # Weight the bare query slightly higher than templates
            weights = torch.tensor(
                [1.6] + [1.0] * (len(prompts) - 1),
                device=feats.device,
                dtype=feats.dtype,
            ).unsqueeze(1)
            combined = (feats * weights).sum(dim=0)
            combined = combined / combined.norm().clamp(min=1e-6)
            return combined.cpu().numpy().astype(np.float32)

    def _ensure_screenshot_prompts(self) -> tuple[np.ndarray, np.ndarray]:
        if self._ss_pos_vecs is None or self._ss_neg_vecs is None:
            pos_prompts = [
                "a smartphone screenshot with text",
                "a computer screenshot of a webpage or app with text",
                "a screenshot of a chat conversation or text message",
                "a screen capture showing user interface, menus, and written text",
                "a mobile phone screen capture with text and icons",
            ]
            neg_prompts = [
                "a real photograph taken with a camera",
                "a natural photo of people, animals, nature, food, or places",
                "an indoor or outdoor snapshot photo",
            ]
            self._ss_pos_vecs = np.stack([self.encode_text(p) for p in pos_prompts])
            self._ss_neg_vecs = np.stack([self.encode_text(p) for p in neg_prompts])
        return self._ss_pos_vecs, self._ss_neg_vecs

    def detect_text_screenshots(
        self,
        embeddings: np.ndarray,
        has_camera_exif: Sequence[bool],
        filename_hints: Sequence[bool],
    ) -> list[bool]:
        """Classify which images in a batch are screenshots containing text.

        Combines EXIF camera metadata (real camera photos with Make/Model are
        always preserved) with SigLIP 2 zero-shot visual classification so even
        renamed phone screenshots (e.g. '2026-11-17 12.07.17.jpg') are caught,
        while pure photo screenshots without text are kept.
        """
        if len(embeddings) == 0:
            return []
        pos_vecs, neg_vecs = self._ensure_screenshot_prompts()
        emb = np.asarray(embeddings, dtype=np.float32)
        max_pos_sim = (emb @ pos_vecs.T).max(axis=1)
        max_neg_sim = (emb @ neg_vecs.T).max(axis=1)
        pos_probs = 1.0 / (
            1.0 + np.exp(-np.clip(max_pos_sim * self._logit_scale + self._logit_bias, -30.0, 30.0))
        )
        diff = max_pos_sim - max_neg_sim

        flags: list[bool] = []
        for i in range(len(embeddings)):
            if has_camera_exif[i]:
                flags.append(False)
                continue
            if filename_hints[i]:
                is_ss_text = bool(pos_probs[i] >= 0.02 and diff[i] >= 0.01)
            else:
                is_ss_text = bool(pos_probs[i] >= 0.05 and diff[i] >= 0.02)
            flags.append(is_ss_text)
        return flags
