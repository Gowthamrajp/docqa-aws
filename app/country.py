"""Is a visitor in India? Google's terms keep its free API away from users in the EEA, the UK and Switzerland.

Only the public demo asks. app/india-ipv4.txt, made by scripts/india_ranges.py, holds the addresses registered in India.
That says who an address was given to, which is nearly always where it is used, but not always: a company can use an
Indian address abroad, and so can a VPN. The HTTP API has no IPv6 address, so nobody arrives with one.
"""

from bisect import bisect_right
from functools import lru_cache
from ipaddress import IPv4Address, IPv4Network
from pathlib import Path

FILE = Path(__file__).with_name("india-ipv4.txt")


@lru_cache
def _ranges() -> tuple[list[int], list[int]]:
    """The first and the last address of each range, smallest first."""
    lines = FILE.read_text(encoding="ascii").splitlines()
    networks = [IPv4Network(line) for line in lines if not line.startswith("#")]
    return [int(n.network_address) for n in networks], [int(n.broadcast_address) for n in networks]


def in_india(address: str) -> bool:
    try:
        number = int(IPv4Address(address))
    except ValueError:
        return False
    first, last = _ranges()
    at = bisect_right(first, number) - 1
    return at >= 0 and number <= last[at]
