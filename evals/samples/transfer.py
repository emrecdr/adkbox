"""Moves money between accounts."""

from typing import Protocol


class Accounts(Protocol):
    async def balance(self, account: str) -> int: ...

    async def change(self, account: str, cents: int) -> None: ...


async def withdraw(accounts: Accounts, account: str, cents: int) -> None:
    """Take money from an account. Many requests can run at the same time."""
    if cents <= 0:
        raise ValueError("cents must be positive")
    if await accounts.balance(account) < cents:
        raise ValueError("the balance is too low")
    await accounts.change(account, -cents)
