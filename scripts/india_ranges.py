"""Renew app/india-ipv4.txt, the addresses that count as India for the public demo.

python -m scripts.india_ranges

APNIC gives out the internet addresses in Asia and publishes who got which, every day and free to use. A list that is a
few months old is only a little wrong, so this runs by hand.
"""

import urllib.request
from ipaddress import IPv4Address, IPv4Network, collapse_addresses, summarize_address_range

from app.country import FILE

SOURCE = "https://ftp.apnic.net/stats/apnic/delegated-apnic-latest"


def india(report: str) -> list[IPv4Network]:
    """A line of the report: apnic|IN|ipv4|1.6.0.0|131072|20110331|allocated, where 131072 is how many addresses."""
    networks: list[IPv4Network] = []
    for line in report.splitlines():
        fields = line.split("|")
        if fields[1:3] == ["IN", "ipv4"] and fields[6] in ("allocated", "assigned"):
            first = IPv4Address(fields[3])
            networks += summarize_address_range(first, first + int(fields[4]) - 1)
    return list(collapse_addresses(networks))


def main() -> None:
    with urllib.request.urlopen(SOURCE, timeout=120) as reply:
        report = reply.read().decode("ascii", errors="replace")
    [day] = {line.split("|")[2] for line in report.splitlines() if line.startswith("2|apnic|")}
    networks = india(report)
    if len(networks) < 1000:
        raise SystemExit("That isn't the whole report, so the list stays as it was.")
    head = (
        f"# IPv4 addresses registered in India, from APNIC's report of {day}. scripts/india_ranges.py makes this file."
    )
    FILE.write_text("\n".join([head, *map(str, networks)]) + "\n", encoding="ascii", newline="\n")
    print(f"{len(networks)} ranges from the report of {day}")


if __name__ == "__main__":
    main()
