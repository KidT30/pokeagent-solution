"""Offline contracts: synthetic inputs/doubles only, no weights or network.

The state formatter imports the native emulator at module import time. Stub only
that boundary here so inference/parser unit tests do not require libmgba.
"""
import contextlib
import importlib
import io
import os
from pathlib import Path
import sys
import tempfile
import types
import unittest
from unittest.mock import MagicMock, patch

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def import_agents():
    formatter = types.ModuleType("utils.state_formatter")
    for name in ("format_state_for_llm", "format_state_summary",
                 "get_movement_options", "get_party_health_summary"):
        setattr(formatter, name, lambda *args, **kwargs: "synthetic state")
    with patch.dict(sys.modules, {"utils.state_formatter": formatter}):
        return importlib.import_module("agent")


class LocalBackendContract(unittest.TestCase):
    @contextlib.contextmanager
    def fake_backend(self, *, cuda=False, **kwargs):
        import torch
        module = importlib.import_module("utils.local_qwen")
        transformers = types.ModuleType("transformers")
        processor = MagicMock()
        model = MagicMock()
        model.to.return_value = model
        model.generate.return_value = torch.tensor([[10, 11, 12, 21, 22, 99]])
        model.generation_config.eos_token_id = 99
        processor.tokenizer.eos_token_id = 99
        processor.batch_decode.return_value = ["ACTION: RIGHT"]
        processor.apply_chat_template.return_value = "TEMPLATED PROMPT"

        class Batch(dict):
            def to(self, device):
                self.device = device
                return self

        batch = Batch(input_ids=torch.tensor([[10, 11, 12]]))
        processor.return_value = batch
        transformers.AutoProcessor = MagicMock()
        transformers.AutoProcessor.from_pretrained.return_value = processor
        transformers.Qwen2VLForConditionalGeneration = MagicMock()
        transformers.Qwen2VLForConditionalGeneration.from_pretrained.return_value = model
        transformers.StoppingCriteria = type("StoppingCriteria", (), {})
        transformers.StoppingCriteriaList = list
        with tempfile.TemporaryDirectory() as directory, patch.dict(
                sys.modules, {"transformers": transformers}), patch.object(
                torch.cuda, "is_available", return_value=cuda), patch.object(
                module, "log_llm_interaction", create=True) as log:
            backend = module.LocalQwenBackend(directory, **kwargs)
            yield backend, processor, model, batch, transformers, log

    def test_image_and_text_decode_new_tokens_load_once_and_log(self):
        import torch
        from PIL import Image
        for cuda in (False, True):
            with self.subTest(cuda=cuda), self.fake_backend(cuda=cuda) as fixture:
                backend, processor, model, batch, transformers, log = fixture
                image = Image.new("RGB", (28, 28), "white")
                self.assertEqual(backend.get_query(image, "choose", "test"), "ACTION: RIGHT")
                self.assertEqual(backend.get_text_query("explain"), "ACTION: RIGHT")
                loader = transformers.Qwen2VLForConditionalGeneration.from_pretrained
                loader.assert_called_once()
                processor_loader = transformers.AutoProcessor.from_pretrained
                processor_loader.assert_called_once()
                self.assertTrue(loader.call_args.kwargs["local_files_only"])
                self.assertFalse(loader.call_args.kwargs["trust_remote_code"])
                self.assertTrue(loader.call_args.kwargs["use_safetensors"])
                self.assertTrue(processor_loader.call_args.kwargs["local_files_only"])
                self.assertFalse(processor_loader.call_args.kwargs["trust_remote_code"])
                self.assertEqual(loader.call_args.kwargs["torch_dtype"], torch.float16 if cuda else torch.float32)
                model.eval.assert_called_once()
                self.assertEqual(batch.device, "cuda" if cuda else "cpu")
                image_messages = processor.apply_chat_template.call_args_list[0].args[0]
                self.assertEqual(image_messages[0]["content"][0]["type"], "image")
                self.assertEqual(image_messages[0]["content"][1], {"type": "text", "text": "choose"})
                self.assertTrue(processor.apply_chat_template.call_args.kwargs["add_generation_prompt"])
                self.assertFalse(processor.apply_chat_template.call_args.kwargs["tokenize"])
                processed_image = processor.call_args_list[0].kwargs["images"][0]
                self.assertEqual(processed_image.tobytes(), image.tobytes())
                self.assertIs(image_messages[0]["content"][0]["image"], processed_image)
                self.assertNotIn("images", processor.call_args_list[1].kwargs)
                decoded = processor.batch_decode.call_args.args[0]
                self.assertEqual(decoded[0].tolist(), [21, 22, 99])
                generation = model.generate.call_args.kwargs
                self.assertFalse(generation["do_sample"])
                self.assertEqual(generation["max_new_tokens"], 256)
                self.assertEqual(generation["max_time"], 90)
                self.assertTrue(generation["stopping_criteria"])
                self.assertEqual(log.call_count, 2)
                self.assertEqual(backend.last_metrics["device"], "cuda" if cuda else "cpu")
                self.assertGreaterEqual(backend.last_metrics["latency_seconds"], 0)

    def test_native_gba_frame_is_upscaled_nearest_for_small_text(self):
        from PIL import Image
        image=Image.new('RGB',(240,160),'black')
        image.putpixel((10,10),(255,255,255))
        with self.fake_backend() as fixture:
            backend, processor, _, _, _, _ = fixture
            backend.get_query(image,'state','simple_mode')
            processed=processor.call_args.kwargs['images'][0]
            self.assertEqual(processed.size,(720,480))
            self.assertEqual(processed.getpixel((30,30)),(255,255,255))
            self.assertEqual(len(processed.getcolors(720*480)),2)

    def test_simple_mode_keeps_image_state_and_adds_compact_action_contract(self):
        from PIL import Image
        with self.fake_backend() as fixture:
            backend, processor, _, _, _, _ = fixture
            backend.get_query(Image.new('RGB',(28,28)), 'original state and goals', 'simple_mode')
            messages=processor.apply_chat_template.call_args.args[0]
            text=messages[0]['content'][-1]['text']
            self.assertTrue(text.startswith('original state and goals'))
            self.assertIn('Return exactly one line: ACTION:',text)
            self.assertIn('1-4',text)
            self.assertEqual(messages[0]['content'][0]['type'],'image')

    def test_empty_truncated_and_expired_generation_fail_without_actions(self):
        import torch
        with self.fake_backend(max_new_tokens=3) as fixture:
            backend, processor, model, _, _, _ = fixture
            processor.batch_decode.return_value = ["   "]
            with self.assertRaisesRegex(ValueError, "empty"):
                backend.get_text_query("explain")
            processor.batch_decode.return_value = ["ANALYSIS: not finished"]
            model.generate.return_value = torch.tensor([[10, 11, 12, 21, 22, 23]])
            with self.assertRaisesRegex(ValueError, "truncat|incomplete"):
                backend.get_text_query("explain")
            model.generate.return_value = torch.tensor([[10, 11, 12, 21, 22, 99]])
            processor.batch_decode.return_value = ["A complete ordinary text response."]
            self.assertEqual(backend.get_text_query("explain"), "A complete ordinary text response.")

            def expire(**kwargs):
                criterion = kwargs["stopping_criteria"][0]
                criterion.deadline = 0
                self.assertTrue(criterion(None, None))
                return torch.tensor([[10, 11, 12, 21]])

            model.generate.side_effect = expire
            with self.assertRaises(TimeoutError):
                backend.get_text_query("explain")
            self.assertEqual(backend.last_metrics["status"], "error")

    def test_configuration_is_bounded_and_device_can_be_cpu(self):
        with self.fake_backend(cuda=True, device="cpu", max_new_tokens=12, max_time=7) as fixture:
            backend, _, model, _, _, _ = fixture
            self.assertEqual(backend.device, "cpu")
            backend.get_text_query("explain")
            self.assertEqual(model.generate.call_args.kwargs["max_new_tokens"], 12)
            self.assertEqual(model.generate.call_args.kwargs["max_time"], 7)
        for options in ({"max_new_tokens": 0}, {"max_time": 0}, {"max_time": float("inf")},
                        {"load_in_4bit": True}, {"device": "remote"}):
            with self.subTest(options=options), self.assertRaises(ValueError):
                with self.fake_backend(**options):
                    pass

    def test_missing_local_directory_fails_before_loading(self):
        try:
            module = importlib.import_module("utils.local_qwen")
        except ModuleNotFoundError:
            self.fail("LocalQwenBackend is not implemented")
        with patch.dict(os.environ, {}, clear=True), patch.dict(
                sys.modules, {"transformers": MagicMock(), "torch": MagicMock()}):
            with self.assertRaisesRegex(ValueError, "local|directory|absolute"):
                module.LocalQwenBackend("Qwen/Qwen2-VL-2B-Instruct")
            with self.assertRaisesRegex(ValueError, "local|directory|exist"):
                module.LocalQwenBackend(str(ROOT / "does-not-exist-model"))


class SimpleParserContract(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.agent_module = import_agents()

    def setUp(self):
        self.agent = self.agent_module.SimpleAgent(MagicMock())

    def test_strict_actions_accept_buttons_wait_and_bounded_sequences(self):
        self.assertEqual(self.agent._parse_actions("right, A WAIT"), ["RIGHT", "A", "WAIT"])
        self.assertEqual(self.agent._parse_actions(" \nSTART, SELECT\n B "), ["START", "SELECT", "B"])
        self.assertEqual(self.agent._parse_actions(" ".join(["A"] * 10)), ["A"] * 10)

    def test_strict_actions_reject_unknown_malformed_and_oversized(self):
        for response in ("", "Press A", "A,BOGUS", "A.", "A,,B", ",A", "A,", "A; B", "A/B",
                         "A*5", " ".join(["A"] * 11)):
            with self.subTest(response=response), self.assertRaises(ValueError):
                self.agent._parse_actions(response)

    def test_offline_inference_and_parser_errors_reach_supervisor(self):
        from PIL import Image
        frame = Image.new("RGB", (28, 28), "white")
        for failure in (RuntimeError("synthetic inference failure"), "ANALYSIS: A without action"):
            with self.subTest(failure=failure), patch.dict(os.environ, {"POKEAGENT_OFFLINE": "1"}), \
                    contextlib.redirect_stdout(io.StringIO()), patch.object(self.agent, "is_black_frame", return_value=False):
                self.agent.vlm.get_query.side_effect = failure if isinstance(failure, Exception) else None
                self.agent.vlm.get_query.return_value = failure
                with self.assertRaises((RuntimeError, ValueError)):
                    self.agent.step({"frame": frame})
                self.assertEqual(list(self.agent.state.recent_actions), [])

    def test_offline_multiprocess_missing_frame_raises(self):
        entrypoint = self.agent_module.simple_mode_processing_multiprocess
        with patch.dict(os.environ, {"POKEAGENT_OFFLINE": "1"}), patch.dict(
                entrypoint.__globals__, {"get_simple_agent": lambda vlm: self.agent}):
            with self.assertRaises(ValueError):
                entrypoint(self.agent.vlm, {"visual": {"screenshot": None}})

    def test_offline_invalid_frames_are_errors_not_wait(self):
        with patch.dict(os.environ, {"POKEAGENT_OFFLINE": "1"}):
            with self.assertRaises(ValueError):
                self.agent.step({})
            for frame in (None, object()):
                with self.subTest(frame=frame), self.assertRaises(ValueError):
                    self.agent.process_step(frame, {})

    def test_numpy_frames_follow_the_same_inference_path(self):
        import numpy as np
        self.agent.vlm.get_query.return_value = "ACTION: RIGHT"
        with patch.dict(os.environ, {"POKEAGENT_OFFLINE": "1"}), contextlib.redirect_stdout(io.StringIO()), \
                patch.object(self.agent, "is_black_frame", return_value=False), \
                patch.dict(self.agent.process_step.__globals__, {"update_server_metrics": MagicMock()}):
            self.assertEqual(self.agent.process_step(np.ones((28, 28, 3), dtype=np.uint8), {}), ["RIGHT"])
        self.agent.vlm.get_query.assert_called_once()

    def test_structured_response_uses_only_action_section(self):
        actions, _ = self.agent._parse_structured_response(
            "ANALYSIS: A LEFT RIGHT are mentioned, not chosen.\n"
            "REASONING: Try the door.\nACTION:\nUP, A")
        self.assertEqual(actions, ["UP", "A"])
        for response in ("ANALYSIS: press A", "RIGHT", "ACTION:",
                         "ACTION: BOGUS\nANALYSIS: press A", "ACTION: A\nACTION: B",
                         "ACTION: A\nPress RIGHT", "ACTION: " + " ".join(["A"] * 11)):
            with self.subTest(response=response), self.assertRaises(ValueError):
                self.agent._parse_structured_response(response)


class UnifiedAgentContract(unittest.TestCase):
    def test_react_reuses_single_vlm_and_maps_top_level_state(self):
        module = import_agents()
        implementation = MagicMock()
        implementation.step.return_value = "RIGHT"
        args = types.SimpleNamespace(backend="local", model_name="/synthetic/model", scaffold="react")
        with patch.object(module, "VLM") as vlm, patch.object(
                module, "create_react_agent", return_value=implementation) as create, \
                contextlib.redirect_stdout(io.StringIO()):
            agent = module.Agent(args)
            vlm.assert_called_once_with(backend="local", model_name="/synthetic/model")
            create.assert_called_once_with(vlm_client=agent.vlm, verbose=True)
            frame = object()
            payload = {"frame": frame, "player": {"position": {"x": 4, "y": 5}},
                       "map": {"id": 7, "name": "Synthetic room"}, "game": {"is_in_battle": True},
                       "milestones": {"test": {"completed": True}}}
            self.assertEqual(agent.step(payload)["action"], "RIGHT")
            state, screenshot = implementation.step.call_args.args
            self.assertIs(screenshot, frame)
            self.assertNotIn("frame", state)
            self.assertEqual(state["player"], payload["player"])
            self.assertEqual(state["milestones"], payload["milestones"])
            self.assertEqual(state["player_position"], {"x": 4, "y": 5})
            self.assertEqual(state["current_map"], "Synthetic room")
            self.assertTrue(state["battle_active"])
            self.assertIs(payload["frame"], frame)


class VLMOfflineContract(unittest.TestCase):
    def test_offline_rejects_nonlocal_before_autodetection_or_loading(self):
        from utils.vlm import VLM
        loaders = {name: MagicMock() for name in VLM.BACKENDS}
        with patch.dict(os.environ, {"POKEAGENT_OFFLINE": "1"}), patch.object(
                VLM, "BACKENDS", loaders), patch.object(VLM, "_auto_detect_backend") as detect:
            for backend in ("auto", "gemini", "openai", "vertex", "ollama", "openrouter", "unknown"):
                with self.subTest(backend=backend), self.assertRaisesRegex(ValueError, "offline|OFFLINE|local"):
                    VLM("Qwen/Qwen2-VL-2B-Instruct", backend=backend)
            detect.assert_not_called()
            for loader in loaders.values():
                loader.assert_not_called()

    def test_local_selection_uses_hardened_qwen_adapter(self):
        from utils.vlm import VLM
        from utils.local_qwen import LocalQwenBackend
        self.assertIs(VLM.BACKENDS["local"], LocalQwenBackend)
        with patch.dict(os.environ, {"POKEAGENT_OFFLINE": "1"}), patch.object(
                LocalQwenBackend, "__init__", return_value=None) as init:
            vlm = VLM("/synthetic/model", backend="local")
            self.assertIsInstance(vlm.backend, LocalQwenBackend)
            init.assert_called_once_with("/synthetic/model")


if __name__ == "__main__":
    unittest.main()
