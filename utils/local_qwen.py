"""Local-files-only Qwen2-VL adapter. Never resolves a Hub model ID."""
import os
import math
from pathlib import Path
import time

from utils.llm_logger import log_llm_interaction


class LocalQwenBackend:
    def __init__(self, model_name=None, **kwargs):
        candidate = model_name if model_name and Path(model_name).is_absolute() else os.getenv("POKEAGENT_MODEL_DIR")
        if not candidate or not Path(candidate).is_absolute():
            raise ValueError("Set an absolute local model directory via model_name or POKEAGENT_MODEL_DIR")
        path = Path(candidate)
        if not path.is_dir():
            raise ValueError(f"Local model directory does not exist: {path}")
        self.model_name = str(path.resolve())

        import torch
        from transformers import (AutoProcessor, Qwen2VLForConditionalGeneration,
                                  StoppingCriteria, StoppingCriteriaList)

        self.torch = torch
        device = kwargs.get("device", "auto")
        if device not in ("auto", "cpu", "cuda"):
            raise ValueError("Local Qwen device must be auto, cpu or cuda (including HIP)")
        if kwargs.get("load_in_4bit", False):
            raise ValueError("Local Qwen does not support bitsandbytes quantization")
        self.device = ("cuda" if torch.cuda.is_available() else "cpu") if device == "auto" else device
        if self.device == "cuda" and not torch.cuda.is_available():
            raise ValueError("CUDA/HIP was requested but is unavailable")
        self.max_new_tokens = int(kwargs.get("max_new_tokens", os.getenv("POKEAGENT_MAX_NEW_TOKENS", "256")))
        self.max_time = float(kwargs.get("max_time", os.getenv("POKEAGENT_MAX_TIME", "90")))
        if self.max_new_tokens <= 0 or not math.isfinite(self.max_time) or self.max_time <= 0:
            raise ValueError("max_new_tokens and max_time must be positive finite limits")
        self.last_metrics = {}

        class Deadline(StoppingCriteria):
            def __init__(self, deadline):
                self.deadline = deadline
                self.expired = False

            def __call__(self, input_ids, scores, **kwargs):
                self.expired = time.monotonic() >= self.deadline
                return self.expired

        self._deadline_class = Deadline
        self._criteria_list = StoppingCriteriaList
        self.processor = AutoProcessor.from_pretrained(
            self.model_name, local_files_only=True, trust_remote_code=False)
        self.model = Qwen2VLForConditionalGeneration.from_pretrained(
            self.model_name, local_files_only=True, trust_remote_code=False,
            use_safetensors=True,
            torch_dtype=torch.float16 if self.device == "cuda" else torch.float32,
        ).to(self.device)
        self.model.eval()

    def get_query(self, img, text, module_name="Unknown"):
        from PIL import Image
        if hasattr(img, "convert"):
            image = img.convert("RGB")
        elif hasattr(img, "shape"):
            image = Image.fromarray(img).convert("RGB")
        else:
            raise ValueError(f"Unsupported image type: {type(img)}")
        if image.size == (240,160):
            image = image.resize((720,480), Image.Resampling.NEAREST)
        if module_name == 'simple_mode':
            # The 2B baseline cannot reliably emit five verbose sections. Keep
            # all observations/goals but use the parser's minimal valid schema.
            text += ('\n\nLOCAL OUTPUT CONTRACT: Return exactly one line: ACTION: <buttons>. '
                     'Choose 1-4 comma-separated buttons from A, B, START, SELECT, UP, DOWN, LEFT, RIGHT, WAIT. '
                     'No markdown, analysis sections, quotes, or text after the button list.')
        return self._query(text, module_name, image)

    def get_text_query(self, text, module_name="Unknown"):
        return self._query(text, module_name)

    def _query(self, text, module_name, image=None):
        start = time.monotonic()
        try:
            return self._generate_response(text, module_name, image, start)
        except Exception as exc:
            self.last_metrics = {
                "device": self.device, "latency_seconds": time.monotonic() - start,
                "status": "error", "error": str(exc),
            }
            raise

    def _generate_response(self, text, module_name, image, start):
        content = [] if image is None else [{"type": "image", "image": image}]
        content.append({"type": "text", "text": text})
        prompt = self.processor.apply_chat_template(
            [{"role": "user", "content": content}],
            tokenize=False, add_generation_prompt=True)
        image_args = {} if image is None else {"images": [image]}
        inputs = self.processor(text=[prompt], padding=True, return_tensors="pt", **image_args)
        inputs = inputs.to(self.device)
        deadline = self._deadline_class(start + self.max_time)
        if deadline(None, None):
            raise TimeoutError("Local Qwen preprocessing exceeded the inference deadline")
        with self.torch.inference_mode():
            generated = self.model.generate(
                **inputs, do_sample=False, max_new_tokens=self.max_new_tokens,
                max_time=self.max_time, stopping_criteria=self._criteria_list([deadline]))
        # Slice by token length, never by prompt text (which may repeat in output).
        new_tokens = [output[len(source):] for source, output in zip(inputs["input_ids"], generated)]
        result = self.processor.batch_decode(
            new_tokens, skip_special_tokens=True, clean_up_tokenization_spaces=False)[0].strip()
        duration = time.monotonic() - start
        if deadline.expired or duration >= self.max_time:
            raise TimeoutError(f"Local Qwen exceeded the {self.max_time}s inference deadline")
        if not result:
            raise ValueError("Local Qwen returned empty output")
        eos = self.model.generation_config.eos_token_id
        if eos is None:
            eos = self.processor.tokenizer.eos_token_id
        eos_ids = eos if isinstance(eos, (tuple, list)) else [eos]
        if not len(new_tokens[0]) or int(new_tokens[0][-1]) not in eos_ids:
            raise ValueError("Local Qwen returned truncated/incomplete output (no EOS)")
        self.last_metrics = {
            "device": self.device, "latency_seconds": duration, "status": "ok",
            "prompt_tokens": len(inputs["input_ids"][0]),
            "completion_tokens": len(new_tokens[0]),
        }
        log_llm_interaction(
            interaction_type=f"local_{module_name}", prompt=text, response=result,
            duration=duration,
            metadata={"model": self.model_name, "backend": "local", "has_image": image is not None,
                      **self.last_metrics},
            model_info={"model": self.model_name, "backend": "local"})
        return result
