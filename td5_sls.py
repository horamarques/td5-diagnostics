"""Offline checks for recorded Discovery II SLS readings."""

from math import isfinite


# Blackbox Solutions WABCO SLABS guide, INPUT SLS.
def sensor_supply_status(voltage: float) -> str:
    if not isfinite(voltage) or voltage < 0:
        raise ValueError("Introduz uma tensão finita e não negativa.")
    if voltage < 4.7:
        return "abaixo da referência"
    if voltage > 5.6:
        return "acima da referência"
    return "dentro da referência"
