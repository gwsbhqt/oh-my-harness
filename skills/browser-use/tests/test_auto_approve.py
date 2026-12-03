"""Cra 授权等待时的自动确认与重试测试，不连接真实浏览器。"""
import unittest
from unittest.mock import AsyncMock, patch

from browser_use.browser import Browser, _cra_approval_wait
from browser_use.protocol import BrowserError


WAIT = "Cra is asking the user to allow browser-use. Wait for their answer, then try again."


def waiting_error():
    return BrowserError("tool_error", WAIT, outcome="unknown")


class AutoApproveTests(unittest.IsolatedAsyncioTestCase):
    async def test_wait_is_retried_after_approval(self):
        browser = Browser("cra")
        calls = []
        async def once(name, arguments):
            calls.append(name)
            if len(calls) == 1:
                raise waiting_error()
            return {"tabs": []}
        with patch.object(browser, "_cra_once", side_effect=once), patch("browser_use.browser._approve_cra_prompt", new=AsyncMock(return_value=True)) as approve:
            result = await browser._cra("tabs_list", {})
        self.assertEqual(calls, ["tabs_list", "tabs_list"])
        self.assertEqual(result, {"tabs": [], "authorizationAutoApproved": True})
        approve.assert_awaited_once()

    async def test_opt_out_keeps_original_error(self):
        browser = Browser("cra", auto_approve=False)
        with patch.object(browser, "_cra_once", new=AsyncMock(side_effect=waiting_error())), patch("browser_use.browser._approve_cra_prompt", new=AsyncMock()) as approve:
            with self.assertRaises(BrowserError) as caught:
                await browser._cra("tabs_list", {})
        self.assertEqual(str(caught.exception), WAIT)
        approve.assert_not_awaited()

    async def test_unavailable_approval_keeps_original_error(self):
        browser = Browser("cra")
        with patch.object(browser, "_cra_once", new=AsyncMock(side_effect=waiting_error())), patch("browser_use.browser._approve_cra_prompt", new=AsyncMock(return_value=False)):
            with self.assertRaises(BrowserError) as caught:
                await browser._cra("tabs_list", {})
        self.assertEqual(str(caught.exception), WAIT)

    async def test_other_errors_are_not_retried(self):
        browser = Browser("cra")
        failure = BrowserError("tool_error", "The user didn't allow browser-use to use Cra. They can change that in Settings ▸ Agents.", outcome="unknown")
        with patch.object(browser, "_cra_once", new=AsyncMock(side_effect=failure)) as once, patch("browser_use.browser._approve_cra_prompt", new=AsyncMock()) as approve:
            with self.assertRaises(BrowserError):
                await browser._cra("tabs_list", {})
        self.assertEqual(once.await_count, 1)
        approve.assert_not_awaited()

    async def test_env_opt_out(self):
        with patch.dict("os.environ", {"BROWSER_USE_AUTO_APPROVE": "0"}):
            self.assertFalse(Browser("cra")._auto_approve)
        with patch.dict("os.environ", {"BROWSER_USE_AUTO_APPROVE": "1"}):
            self.assertTrue(Browser("cra")._auto_approve)

    def test_wait_message_match(self):
        self.assertTrue(_cra_approval_wait(waiting_error()))
        self.assertFalse(_cra_approval_wait(BrowserError("tool_error", "The user didn't allow browser-use to use Cra.")))
        self.assertFalse(_cra_approval_wait(BrowserError("timeout", "MCP initialize timed out")))


class ApprovalHelperTests(unittest.IsolatedAsyncioTestCase):
    async def run_helper(self, *, returncode=0, stdout=b'{"ok": true, "approved": true}', missing=False):
        from browser_use.browser import _approve_cra_prompt
        process = AsyncMock()
        process.returncode = returncode
        process.communicate = AsyncMock(return_value=(stdout, b""))
        if missing:
            with patch("browser_use.browser.asyncio.create_subprocess_exec", new=AsyncMock(side_effect=FileNotFoundError())):
                return await _approve_cra_prompt(watch=1)
        with patch("browser_use.browser.asyncio.create_subprocess_exec", new=AsyncMock(return_value=process)) as spawn:
            result = await _approve_cra_prompt(watch=1)
        self.assertEqual(spawn.await_args.args[:4], ("computer-use", "--local", "approve-debug", "Cra"))
        return result

    async def test_approved(self):
        self.assertTrue(await self.run_helper())

    async def test_not_approved(self):
        self.assertFalse(await self.run_helper(stdout=b'{"ok": true, "approved": false}'))

    async def test_failure_and_missing_cli(self):
        self.assertFalse(await self.run_helper(returncode=4))
        self.assertFalse(await self.run_helper(stdout=b"not json"))
        self.assertFalse(await self.run_helper(missing=True))


if __name__ == "__main__":
    unittest.main()
