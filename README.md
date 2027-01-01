# Coinbase Nexus Quant

[![Python](https://img.shields.io/badge/Python-3.12%2B-3776AB.svg)](pyproject.toml)
[![Backend](https://img.shields.io/badge/FastAPI-0.115%2B-009688.svg)](backend/main.py)
[![Frontend](https://img.shields.io/badge/React-18%20%2B%20TypeScript-61DAFB.svg)](frontend/package.json)
[![Safety](https://img.shields.io/badge/Default%20Mode-PAPER-10b981.svg)](.env.example)

![Coinbase Nexus Quant Banner](assets/banner.jpg)

Autonomous Coinbase Spot & Derivatives AI Trading Terminal powered by **FastAPI**, **React / TypeScript**, and local/self-hosted LLM inference. Combines real-time Coinbase Advanced Trade market streaming, quantitative signal generation, paper-first execution safety, and Telegram alerting.

---

## Architecture & Core Modules

```mermaid
flowchart LR
  UI["React + TypeScript Terminal (frontend/)"] <-->|"REST + WebSockets"| API["FastAPI Server (backend/main.py)"]
  API --> AUTH["Google OAuth (backend/auth.py)"]
  API --> QE["Quant Signal Engine (backend/quant_engine.py)"]
  API --> AT["Algo Execution Engine (backend/algo_trader.py)"]
  API --> LLM["Local LLM Service (backend/spark_service.py)"]
  AT --> CB["Coinbase Advanced Trade (backend/coinbase_client.py)"]
  AT --> DB["Persistence Layer (backend/db.py)"]
  AT --> TG["Telegram Alerts (backend/telegram_alerts.py)"]
```

| Module | Responsibility |
| :--- | :--- |
| `backend/main.py` | FastAPI application, WebSocket streaming, and terminal API endpoints |
| `backend/coinbase_client.py` | Coinbase Advanced Trade spot & derivatives client |
| `backend/quant_engine.py` | Quantitative signal generation and market-state evaluation |
| `backend/algo_trader.py` | Execution loop with `TRADING_MODE=PAPER` default safety gate |
| `backend/spark_service.py` | Local OpenAI-compatible LLM integration for trade analysis |
| `backend/auth.py` / `db.py` / `telegram_alerts.py` | Google OAuth, state persistence, and real-time trade notifications |
| `frontend/` | React 18 + TypeScript + Tailwind CSS + Vite trading terminal UI |

---

## Quick Start

1. **Configure environment** (defaults to `TRADING_MODE=PAPER`):
   ```bash
   cp .env.example .env
   ```
2. **Install & start backend:**
   ```bash
   uv sync
   uv run uvicorn backend.main:app --reload
   ```
3. **Start frontend:**
   ```bash
   cd frontend && npm install && npm run dev
   ```
