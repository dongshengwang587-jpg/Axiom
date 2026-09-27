import asyncio

from agent.store.sqlstore.memory_store import MemoryStore
from app.agent.memory.keyword_index import KeywordIndex, _load_stopwords,_normalize
from app.agent.config import get_settings

settings = get_settings()

def test_keyword():
    asyncio.run(main=main())

async def main():
    store = MemoryStore(f"{settings.sql_dir}training_agent.db")
    print(await store.list_all_memories())
    keyword_index = KeywordIndex(store)
    # print(_load_stopwords())
    # print(_normalize("机器 ， 学习"))
    # 1.建立关键词搜索库
    await keyword_index.build()
    print(keyword_index._corpus)
    # 2.执行关键词搜索
    result = keyword_index.search("向工作区部署实验")
    print(result)
