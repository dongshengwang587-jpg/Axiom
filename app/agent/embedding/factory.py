from app.agent.embedding.zhipu import ZhiPuEmbeddingClient
from app.agent.config import get_settings

settings = get_settings()

def create_client():
    if settings.embedding_model_choice == "zhipu":
        return ZhiPuEmbeddingClient(settings.dimension,settings.zhipuai_api_key,settings.zhipu_embedding_url,settings.zhipu_embedding_model)
    else:
        raise NotImplementedError
