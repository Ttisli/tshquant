"""python -m qlab 启动 API 服务。"""
import uvicorn

from .config import get_settings

if __name__ == "__main__":
    s = get_settings()
    uvicorn.run("qlab.api:app", host="0.0.0.0", port=8000, reload=False)
