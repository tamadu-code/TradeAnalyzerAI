from __future__ import annotations

import asyncio
from typing import Any

from src.live.executor import DerivDemoExecutor


class _FakeDemoClient:
    is_oauth = False

    def get_active_account(self, account_mode: str = "demo", allow_real: bool = False) -> dict[str, Any]:
        return {
            "account_id": "VRTC12345",
            "account_type": "demo",
            "balance": 9000.0,
            "currency": "USD",
        }


def test_portfolio_single_flight_and_ttl() -> None:
    async def _run() -> None:
        ex = DerivDemoExecutor(demo_client=_FakeDemoClient())  # type: ignore[arg-type]
        calls: list[str] = []

        async def _fake_rpc(payload: dict[str, Any], timeout: float = 12.0) -> dict[str, Any]:
            if "portfolio" in payload:
                calls.append("portfolio")
                await asyncio.sleep(0.05)
                return {"portfolio": {"contracts": []}}
            if "profit_table" in payload:
                calls.append("profit_table")
                return {"profit_table": {"transactions": []}}
            return {}

        ex._rpc = _fake_rpc  # type: ignore[method-assign]

        # 5 concurrent calls on a cold executor must only invoke `portfolio` ONCE
        results = await asyncio.gather(*(ex.get_demo_trades(limit=10) for _ in range(5)))
        assert len(results) == 5
        assert calls.count("portfolio") == 1
        assert calls.count("profit_table") == 1

    asyncio.run(_run())


def test_portfolio_rate_limit_never_crashes_and_uses_seeded_contracts() -> None:
    async def _run() -> None:
        ex = DerivDemoExecutor(demo_client=_FakeDemoClient())  # type: ignore[arg-type]
        ex.seed_open_contracts(
            [
                {
                    "contract_id": 999001,
                    "symbol": "R_50",
                    "contract_type": "MULTDOWN",
                    "buy_price": 186.93,
                    "purchase_time": 1700000000,
                }
            ]
        )

        async def _fake_rpc(payload: dict[str, Any], timeout: float = 12.0) -> dict[str, Any]:
            if "portfolio" in payload:
                return {"error": {"code": "RateLimit", "message": "You have reached the rate limit for portfolio."}}
            if "proposal_open_contract" in payload:
                return {
                    "proposal_open_contract": {
                        "contract_id": 999001,
                        "underlying_symbol": "R_50",
                        "contract_type": "MULTDOWN",
                        "buy_price": 186.93,
                        "profit": 150.29,
                        "profit_percentage": 80.4,
                        "entry_spot": 68.7394,
                        "current_spot": 68.4436,
                        "status": "open",
                        "is_sold": 0,
                    }
                }
            if "profit_table" in payload:
                return {"error": {"code": "RateLimit", "message": "Rate limit"}}
            return {}

        ex._rpc = _fake_rpc  # type: ignore[method-assign]

        # Must NOT raise RuntimeError("Deriv Portfolio Error: ...") and must still return the seeded Vol 50 trade
        book = await ex.get_demo_trades(limit=25)
        assert book["account_id"] == "VRTC12345"
        assert len(book["open_trades"]) == 1
        assert book["open_trades"][0]["symbol"] == "R_50"
        assert book["open_trades"][0]["profit"] == 150.29

        # Even an unseeded cold executor must NOT raise on portfolio RateLimit
        ex_empty = DerivDemoExecutor(demo_client=_FakeDemoClient())  # type: ignore[arg-type]
        ex_empty._rpc = _fake_rpc  # type: ignore[method-assign]
        empty_book = await ex_empty.get_demo_trades(limit=25)
        assert empty_book["open_trades"] == []

    asyncio.run(_run())


def test_trailing_stop_price_moves_into_profit_for_sell_and_buy() -> None:
    from src.api.server import _compute_trailing_stop_price

    # Vol 50 SELL: entry 68.7394, current 68.4436 (+$150.29), locked floor +$102.81
    sell_trade = {
        "contract_type": "MULTDOWN",
        "entry_spot": 68.7394,
        "current_spot": 68.4436,
        "stop_loss_price": 69.0831,
        "take_profit_price": 68.0520,
        "buy_price": 186.93,
        "stop_loss_usd": 186.93,
        "take_profit_usd": 373.86,
        "profit": 150.29,
    }
    sl_locked_sell = _compute_trailing_stop_price(sell_trade, 102.81)
    assert sl_locked_sell is not None
    # For a SELL with locked profit, moved SL must be BELOW entry and ABOVE current price
    assert 68.4436 < sl_locked_sell < 68.7394

    # EURUSD BUY: entry 1.07000, current 1.07400 (+$150), locked floor +$100
    buy_trade = {
        "contract_type": "MULTUP",
        "entry_spot": 1.07000,
        "current_spot": 1.07400,
        "stop_loss_price": 1.06600,
        "take_profit_price": 1.07800,
        "buy_price": 150.0,
        "stop_loss_usd": 150.0,
        "take_profit_usd": 300.0,
        "profit": 150.0,
    }
    sl_locked_buy = _compute_trailing_stop_price(buy_trade, 100.0)
    assert sl_locked_buy is not None
    # For a BUY with locked profit, moved SL must be ABOVE entry and BELOW current price
    assert 1.07000 < sl_locked_buy < 1.07400

