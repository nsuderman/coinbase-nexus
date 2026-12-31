# Coinbase Nexus Quant

Autonomous Coinbase Spot & Derivatives AI Trading Terminal powered by **FastAPI**, **React / TypeScript**, and local/self-hosted LLM inference.

## Architecture
* **Backend (`backend/`):** Python 3.12+ FastAPI service (`main.py`), Coinbase Advanced Trade client (`coinbase_client.py`), algorithmic execution engine (`algo_trader.py`), quantitative signal engine (`quant_engine.py`), local LLM integration (`spark_service.py`), SQLite/DB persistence (`db.py`), Google OAuth (`auth.py`), and Telegram alerts (`telegram_alerts.py`).
* **Frontend (`frontend/`):** React 18 + TypeScript + Tailwind CSS + Vite trading terminal UI.
* **Safety:** Defaults to `TRADING_MODE=PAPER` in `.env.example` for paper-trading simulation before live execution.

## Setup
1. Copy `.env.example` to `.env` and configure your Coinbase CDP API keys, OAuth settings, and LLM endpoint.
2. Install Python dependencies:
   ```bash
   uv sync
   ```
3. Run the FastAPI backend:
   ```bash
   uv run uvicorn backend.main:app --reload
   ```
4. Build or run the frontend:
   ```bash
   cd frontend && npm install && npm run dev
   ```
