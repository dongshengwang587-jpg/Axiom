import asyncio
from dataclasses import dataclass


@dataclass
class Exception_Result:
    conversation_id:str
    experiment_id: str
    channel:str
    exception_type:str
    exception_suggestion:str

class ExceptionBus:
    def __init__(self):
        self.exception:asyncio.Queue[Exception_Result] = asyncio.Queue()


    async def consume_exception_results(self) -> Exception_Result:
        while True:
            exception_result = await self.exception.get()
            return exception_result

    async def publish_exception_result(self, exception_result: Exception_Result) -> None:
        await self.exception.put(exception_result)
