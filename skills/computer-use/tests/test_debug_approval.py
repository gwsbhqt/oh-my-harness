"""浏览器授权弹窗的识别与点击测试，不操作真实应用。"""
import asyncio
import unittest
from unittest.mock import patch

import computer_use


REF = {"id": 42, "pid": 123, "startedAt": 123.5, "bundleId": "com.google.Chrome"}
CRA_REF = {"id": 43, "pid": 124, "startedAt": 124.5, "bundleId": "dk.kildahl.cra"}


def prompt(**extra):
    return {"snapshot": "fixture", "window": REF, "elements": [
        {"idx": 1, "role": "AXStaticText", "label": "允许远程调试"},
        {"idx": 2, "role": "AXButton", "label": "允许"}], **extra}


def cra_prompt(**extra):
    return {"snapshot": "fixture", "window": CRA_REF, "elements": [
        {"idx": 10, "role": "AXStaticText", "label": "Let \u201cbrowser-use\u201d use Cra?"},
        {"idx": 11, "role": "AXButton", "label": "Don\u2019t Allow"},
        {"idx": 12, "role": "AXButton", "label": "Allow"}], **extra}


class DebugApprovalTests(unittest.IsolatedAsyncioTestCase):
    async def test_unique_prompt_stays_bound_without_claim_activation_or_restore(self):
        from unittest.mock import AsyncMock
        contexts = []
        replies = iter([prompt(), prompt(), {}, {"windows": []}])
        async def native(*args, **kwargs):
            contexts.append((args, computer_use._window_ref.get()))
            return next(replies)
        with patch("computer_use.cli", side_effect=native), patch("computer_use.asyncio.create_subprocess_exec", new=AsyncMock(side_effect=AssertionError("不得激活或恢复桌面"))):
            result = await computer_use.approve_debugging("Google Chrome", watch=0)
        self.assertTrue(result["approved"])
        self.assertFalse(result["connectionVerified"])
        self.assertEqual(contexts[0][1], None)
        self.assertEqual(contexts[1][1], REF)
        self.assertEqual(contexts[2][1], REF)
        self.assertIn("--require-focus", contexts[2][0])
        self.assertEqual(contexts[3][1], None)
        self.assertTrue(all(args[1] == REF["bundleId"] for args, _ in contexts))
        self.assertFalse(any(c[0][0] == "owner" for c in contexts))

    async def test_unsupported_browser_is_refused_without_observation(self):
        from unittest.mock import AsyncMock
        for selector in ("Safari", "com.apple.Safari"):
            with self.subTest(selector=selector), patch("computer_use.cli", new=AsyncMock()) as native:
                with self.assertRaises(computer_use.ComputerUseError) as caught:
                    await computer_use.approve_debugging(selector, watch=0)
                self.assertEqual(caught.exception.outcome, "not_sent")
                native.assert_not_awaited()

        with patch("computer_use.cli", new=AsyncMock(return_value=prompt(window={**REF, "bundleId": "dk.kildahl.cra"}))) as native:
            with self.assertRaises(computer_use.ComputerUseError) as caught:
                await computer_use.approve_debugging("Google Chrome", watch=0)
            self.assertEqual(caught.exception.outcome, "not_sent")
            native.assert_awaited_once_with("snap", REF["bundleId"], "--max", 800, "--no-webmode")

    async def test_settings_and_incomplete_non_prompt_are_observation_only(self):
        from unittest.mock import AsyncMock
        settings = {"elements": [{"role": "AXCheckBox", "label": "Allow remote debugging for this browser instance"}], "truncated": True}
        with patch("computer_use.cli", new=AsyncMock(return_value=settings)) as native:
            result = await computer_use.approve_debugging("Google Chrome", watch=0)
        self.assertEqual(result, {"approved": False, "reason": "no_prompt"})
        self.assertEqual(native.await_count, 1)

    async def test_incomplete_ambiguous_or_changed_prompt_refuses_before_click(self):
        from unittest.mock import AsyncMock
        ambiguous = prompt()
        ambiguous["elements"] = ambiguous["elements"] + [{"idx": 3, "role": "AXButton", "label": "Allow"}]
        for replies in ([prompt(truncated=True)], [ambiguous], [prompt(), {"elements": []}], [prompt(), prompt(timedOut=True)]):
            with self.subTest(replies=replies), patch("computer_use.cli", new=AsyncMock(side_effect=replies)) as native:
                with self.assertRaises(computer_use.ComputerUseError) as caught:
                    await computer_use.approve_debugging("Google Chrome", watch=0)
                self.assertEqual(caught.exception.outcome, "not_sent")
                self.assertTrue(all(call.args[0] == "snap" for call in native.await_args_list))

    async def test_focus_change_or_unknown_click_is_propagated_without_replay(self):
        from unittest.mock import AsyncMock
        for outcome in ("not_sent", "unknown"):
            failure = computer_use.ComputerUseError("目标窗口必须在前台；不会自动激活", 4, "click", outcome=outcome)
            with patch("computer_use.cli", new=AsyncMock(side_effect=[prompt(), prompt(), failure])) as native:
                with self.assertRaises(computer_use.ComputerUseError) as caught:
                    await computer_use.approve_debugging("Google Chrome", watch=0)
                self.assertEqual(caught.exception.outcome, outcome)
                self.assertEqual(native.await_count, 3)

    async def test_on_ready_runs_before_first_observation(self):
        events = []
        async def native(*args, **kwargs):
            events.append("observe")
            return {"elements": []}
        with patch("computer_use.cli", side_effect=native):
            await computer_use.approve_debugging("Google Chrome", watch=0, on_ready=lambda: events.append("ready"))
        self.assertEqual(events, ["ready", "observe"])


class CraApprovalTests(unittest.IsolatedAsyncioTestCase):
    async def test_sheet_clicked_without_focus_or_activation(self):
        from unittest.mock import AsyncMock
        contexts = []
        replies = iter([cra_prompt(), cra_prompt(), {}, {"elements": []}])
        async def native(*args, **kwargs):
            contexts.append((args, computer_use._window_ref.get()))
            return next(replies)
        with patch("computer_use.cli", side_effect=native), patch("computer_use.asyncio.create_subprocess_exec", new=AsyncMock(side_effect=AssertionError("不得激活或恢复桌面"))):
            result = await computer_use.approve_debugging("Cra", watch=0)
        self.assertEqual(result, {"approved": True, "clicked": "Allow", "count": 1, "app": "Cra", "connectionVerified": False})
        self.assertEqual(contexts[0][0], ("snap", "dk.kildahl.cra", "--window", "1", "--max", 400, "--depth", "8", "--no-webmode"))
        self.assertEqual(contexts[0][1], None)
        self.assertEqual(contexts[1][1], CRA_REF)
        self.assertEqual(contexts[2][1], CRA_REF)
        self.assertNotIn("--require-focus", contexts[2][0])
        self.assertIn("--snapshot", contexts[2][0])
        self.assertEqual(contexts[3][1], None)

    async def test_bundle_selector_accepted(self):
        from unittest.mock import AsyncMock
        with patch("computer_use.cli", new=AsyncMock(return_value={"elements": []})):
            result = await computer_use.approve_debugging("dk.kildahl.cra", watch=0)
        self.assertEqual(result, {"approved": False, "reason": "no_prompt"})

    async def test_ambiguous_or_partial_sheet_is_not_clicked(self):
        from unittest.mock import AsyncMock
        two_allow = cra_prompt()
        two_allow["elements"] = two_allow["elements"] + [{"idx": 13, "role": "AXButton", "label": "Allow"}]
        title_only = {"elements": [{"idx": 10, "role": "AXStaticText", "label": "Let \u201cbrowser-use\u201d use Cra?"}]}
        for data in (two_allow, title_only):
            with self.subTest(data=data), patch("computer_use.cli", new=AsyncMock(return_value=data)) as native:
                result = await computer_use.approve_debugging("Cra", watch=0)
                self.assertEqual(result, {"approved": False, "reason": "no_prompt"})
                self.assertTrue(all(call.args[0] == "snap" for call in native.await_args_list))

    async def test_changed_sheet_or_incomplete_full_snapshot_refuses_before_click(self):
        from unittest.mock import AsyncMock
        for replies in ([cra_prompt(), {"elements": []}], [cra_prompt(), cra_prompt(truncated=True)]):
            with self.subTest(replies=replies), patch("computer_use.cli", new=AsyncMock(side_effect=replies)) as native:
                with self.assertRaises(computer_use.ComputerUseError) as caught:
                    await computer_use.approve_debugging("Cra", watch=0)
                self.assertEqual(caught.exception.outcome, "not_sent")
                self.assertTrue(all(call.args[0] == "snap" for call in native.await_args_list))

    async def test_window_bound_refusal_still_clicks_nothing(self):
        from unittest.mock import AsyncMock
        wrong = cra_prompt(window={**CRA_REF, "bundleId": "com.google.Chrome"})
        with patch("computer_use.cli", new=AsyncMock(return_value=wrong)) as native:
            with self.assertRaises(computer_use.ComputerUseError) as caught:
                await computer_use.approve_debugging("Cra", watch=0)
            self.assertEqual(caught.exception.outcome, "not_sent")
            self.assertTrue(all(call.args[0] == "snap" for call in native.await_args_list))

    async def test_no_window_means_no_prompt(self):
        from unittest.mock import AsyncMock
        failure = computer_use.ComputerUseError("窗口下标越界，未回退当前窗", 3, "snap")
        with patch("computer_use.cli", new=AsyncMock(side_effect=failure)) as native:
            result = await computer_use.approve_debugging("Cra", watch=0)
        self.assertEqual(result, {"approved": False, "reason": "no_prompt"})
        self.assertEqual(native.await_count, 1)


if __name__ == "__main__":
    unittest.main()
