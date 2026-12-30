import unittest
from unittest.mock import AsyncMock

from td5_probe import probe


class ProbeTests(unittest.IsolatedAsyncioTestCase):
    async def test_verified_frame_in_buffer(self):
        replies = {"AT FI": b"BUS INIT: OK\r>", "AT BD": b"05 03 C1 57 8F AA 00\r>"}
        command = AsyncMock(side_effect=lambda name: replies.get(name, b"OK\r>"))
        self.assertTrue(await probe(command, lambda _: None))
        self.assertEqual(command.await_args.args, ("AT PC",))

    async def test_adapter_success_without_frame_is_inconclusive(self):
        command = AsyncMock(return_value=b"OK\r>")
        self.assertFalse(await probe(command, lambda _: None))
        self.assertEqual(command.await_args.args, ("AT PC",))

    async def test_bad_checksum_is_rejected(self):
        replies = {"AT FI": b"03 C1 57 8F AB\r>"}
        command = AsyncMock(side_effect=lambda name: replies.get(name, b"OK\r>"))
        self.assertFalse(await probe(command, lambda _: None))

    async def test_rejected_fast_init_uses_automatic_init_on_protocol_five(self):
        replies = {
            "AT FI": b"AT FI\r?\r>",
            "AT DPN": b"AT DPN\r5\r>",
            "81": b"81\r03 C1 57 8F AA\r>",
        }
        command = AsyncMock(side_effect=lambda name: replies.get(name, b"OK\r>"))
        self.assertTrue(await probe(command, lambda _: None))
        self.assertEqual([call.args[0] for call in command.await_args_list][-4:],
                         ["AT DPN", "81", "AT BD", "AT PC"])

    async def test_fallback_accepts_echoed_automatic_protocol_five(self):
        replies = {
            "AT FI": b"AT FI\r?\r>",
            "AT DPN": b"AT DPN\rA5\r>",
            "81": b"81\r03 C1 57 8F AA\r>",
        }
        command = AsyncMock(side_effect=lambda name: replies.get(name, b"OK\r>"))
        self.assertTrue(await probe(command, lambda _: None))

    async def test_fallback_requires_protocol_five(self):
        replies = {"AT FI": b"?\r>", "AT DPN": b"A0\r>"}
        command = AsyncMock(side_effect=lambda name: replies.get(name, b"OK\r>"))
        self.assertFalse(await probe(command, lambda _: None))
        self.assertNotIn("81", [call.args[0] for call in command.await_args_list])

    async def test_rejected_configuration_prevents_init(self):
        command = AsyncMock(return_value=b"?\r>")
        with self.assertRaisesRegex(ValueError, "AT M0"):
            await probe(command, lambda _: None)
        command.assert_awaited_once_with("AT M0")

    async def test_slow_init_logs_keywords_and_requires_a_td5_frame(self):
        replies = {"AT SI": b"BUS INIT: ...OK\r>", "AT KW": b"57 8F\r>"}
        command = AsyncMock(side_effect=lambda name: replies.get(name, b"OK\r>"))
        transcript = []
        self.assertFalse(await probe(command, transcript.append, slow=True))
        calls = [call.args[0] for call in command.await_args_list]
        self.assertIn("AT TP 4", calls)
        self.assertIn("AT IIA 81", calls)
        self.assertNotIn("AT FI", calls)
        self.assertEqual(calls[-4:], ["AT SI", "AT KW", "AT BD", "AT PC"])
        self.assertIn("AT KW -> 57 8F", transcript)

    async def test_explicit_tester_address_is_set_before_fast_init(self):
        command = AsyncMock(return_value=b"OK\r>")
        await probe(command, lambda _: None, explicit_tester=True)
        calls = [call.args[0] for call in command.await_args_list]
        self.assertLess(calls.index("AT TA F7"), calls.index("AT SH 81 13 F7"))
        self.assertLess(calls.index("AT SH 81 13 F7"), calls.index("AT FI"))
