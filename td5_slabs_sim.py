"""Simulated SLABS and rear suspension, so that the height control runs without a car.

Every number here is invented. A simulation shows how the program reacts. It says
nothing about how fast, or whether, a real car moves.
"""
from td5_slabs import (CURRENT_FAULTS, DOORS, HEIGHTS, LOWER_LEFT, LOWER_RIGHT, LOGGED_FAULTS,
                       RAISE_LEFT, RAISE_RIGHT, START, STOP, WHEEL_SPEEDS, read_request)

ROUTINES = {RAISE_LEFT: ("left", 1.2), RAISE_RIGHT: ("right", 1.2),
            LOWER_LEFT: ("left", -2.0), LOWER_RIGHT: ("right", -2.0)}


def framed(*payload: int) -> bytes:
    frame = bytes((len(payload), *payload))
    return frame + bytes((sum(frame) & 0xFF,))


class SimulatedCar:
    """Answers complete frames like the K-line cable and keeps its own clock.

    stuck: readings that never change, as (left, right), whatever the car does.
    leak: counts lost each second on the left side.
    """

    def __init__(self, left=130.0, right=132.0, *, stuck=None, leak=0.0, logged=()):
        self.height = {"left": float(left), "right": float(right)}
        self.stuck, self.leak = stuck, leak
        self.door_open, self.wheel_speeds = False, (124, 124, 124, 124)
        self.logged, self.current = set(logged), set()  # faults, as (byte, bit)
        self.gain = 1.0  # Negative makes the car move against the command.
        self.silent = set()  # Requests that get no answer.
        self.sent, self.now = [], 0.0
        self.uart, self.tx, self.rx = True, bytearray(), bytearray()

    def clock(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.now += seconds
        self.height["left"] -= self.leak * seconds

    def set_baudrate(self, baud):
        pass

    def set_line_property(self, *args):
        pass

    def set_bitmode(self, mask, mode):
        self.uart = mode == "uart"

    def purge_buffers(self):
        self.rx.clear()

    def write_data(self, data):
        if not self.uart:
            return
        self.tx.extend(data)
        self.rx.extend(data)
        size = (self.tx[0] & 0x3F) + 4 if self.tx[0] & 0x80 else self.tx[0] + 2
        if len(self.tx) == size:
            request = bytes(self.tx)
            self.tx.clear()
            self.sent.append(request)
            if request not in self.silent:
                self.rx.extend(self.answer(request))

    def read_data_bytes(self, size, attempt=1):
        data = bytes(self.rx[:size])
        del self.rx[:size]
        return data

    def answer(self, request: bytes) -> bytes:
        if request in ROUTINES:
            side, change = ROUTINES[request]
            self.height[side] += change * self.gain
            return framed(0x71, request[2], 0x20)
        if request == START:
            return framed(0xC1, 0x57, 0x8F)
        if request == STOP:
            return framed(0xC2)
        if request == bytes.fromhex("03 14 FF FF 15"):
            self.logged = set(self.current)
            return framed(0x54)
        for lid, faults in ((LOGGED_FAULTS, self.logged), (CURRENT_FAULTS, self.current)):
            if request == read_request(lid):
                return framed(0x61, lid, *(sum(1 << bit for byte, bit in faults if byte == index)
                                           for index in range(16)))
        if request == read_request(HEIGHTS):
            left, right = self.stuck or self.height.values()
            return framed(0x61, HEIGHTS, *(max(0, min(255, round(value))) for value in (left, right)),
                          0x0F, 0x0F)
        if request == read_request(DOORS):
            return framed(0x61, DOORS, int(self.door_open), 0x0F, 0x0F, 0x0F)
        if request == read_request(WHEEL_SPEEDS):
            speeds = b"".join(speed.to_bytes(2, "little") for speed in self.wheel_speeds)
            return framed(0x61, WHEEL_SPEEDS, *speeds)
        return framed(0x7F, request[1], 0x12)
