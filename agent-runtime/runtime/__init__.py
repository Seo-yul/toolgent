import sys

from runtime import orjson_shim

# 체크포인터와 langgraph-sdk 가 import 하기 전에 건다. 까닭은 orjson_shim.py 가 적는다
sys.modules["orjson"] = orjson_shim  # type: ignore[assignment]
