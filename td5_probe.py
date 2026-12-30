"""Experimental ELM327 K-line initialization probes for the Discovery II Td5."""

FAST_SETUP = ("AT M0", "AT TP 5", "AT IB 10", "AT H1", "AT KW0", "AT SH 81 13 F7", "AT SW 00")
SLOW_SETUP = ("AT M0", "AT TP 4", "AT IB 10", "AT H1", "AT KW0", "AT IIA 81", "AT SW 00")


def reply_lines(reply: bytes) -> list[str]:
    return [line.strip() for line in reply.partition(b">")[0].decode(
        "ascii", errors="replace"
    ).splitlines() if line.strip()]


def has_start_reply(lines: list[str], *, buffer_dump: bool = False) -> bool:
    for line in lines:
        # Require an entire hex line, including the ECU's length and checksum.
        try:
            frame = bytes.fromhex("".join(line.split()))
        except ValueError:
            continue
        if buffer_dump:
            if not frame or frame[0] != 5:
                continue
            frame = frame[1:6]
        if (
            len(frame) == 5
            and frame[:2] == bytes((3, 0xC1))
            and (sum(frame[:-1]) & 0xFF) == frame[-1]
        ):
            return True
    return False


async def probe(command, report, *, slow: bool = False, explicit_tester: bool = False) -> bool:
    async def exchange(name):
        lines = reply_lines(await command(name))
        report(f"{name} -> {' | '.join(lines) or '(empty reply)'}")
        return lines

    for name in SLOW_SETUP if slow else FAST_SETUP:
        if name == "AT SH 81 13 F7" and explicit_tester:
            if "OK" not in await exchange("AT TA F7"):
                raise ValueError("Adapter rejected AT TA F7")
        if "OK" not in await exchange(name):
            raise ValueError(f"Adapter rejected {name}")

    try:
        init = await exchange("AT SI" if slow else "AT FI")
        init_ok = any(line in ("OK", "BUS INIT: OK", "BUS INIT: ...OK") for line in init)
        if slow and init_ok:
            await exchange("AT KW")
        if not slow and "?" in init:
            if not {"5", "A5"}.intersection(await exchange("AT DPN")):
                report("Automatic fast init skipped: adapter did not confirm protocol 5.")
                return False
            report("AT FI was rejected. Trying fast init on the first K-line request.")
            init = await exchange("81")
            init_ok = any(line in ("OK", "BUS INIT: OK") for line in init)
        dump = await exchange("AT BD")
        return has_start_reply(init) or (
            init_ok and has_start_reply(dump, buffer_dump=True)
        )
    finally:
        try:
            await exchange("AT PC")
        except (OSError, RuntimeError, ValueError) as error:
            report(f"Could not close adapter protocol: {error}")
