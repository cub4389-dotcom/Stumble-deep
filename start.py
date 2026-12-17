import asyncio
import os
import uvicorn
from app.main import app
from app.discord_bot import run_bot

async def serve_api():
    config = uvicorn.Config(app, host='0.0.0.0', port=int(os.getenv('PORT', '8000')), log_level='info')
    server = uvicorn.Server(config)
    await server.serve()

async def serve_bot():
    await asyncio.to_thread(run_bot)

async def main():
    await asyncio.gather(serve_api(), serve_bot())

if __name__ == '__main__':
    asyncio.run(main())
