import logging
from typing import Any

class AgentLogger:


    def __init__(
        self,
        name:str
    ):

        self.logger = logging.getLogger(name)



    def info(
        self,
        message:str,
        **kwargs:Any
    ):

        self.logger.info(
            self._format(
                message,
                kwargs
            )
        )


    def warning(
        self,
        message:str,
        **kwargs:Any
    ):

        self.logger.warning(
            self._format(
                message,
                kwargs
            )
        )


    def error(
        self,
        message:str,
        **kwargs:Any
    ):

        self.logger.error(
            self._format(
                message,
                kwargs
            )
        )


    def exception(
        self,
        message:str,
        **kwargs:Any
    ):

        self.logger.exception(
            self._format(
                message,
                kwargs
            )
        )



    def _format(
        self,
        message:str,
        data:dict
    ):

        if not data:
            return message

        context = " ".join(
            [
                f"{k}={v}"
                for k,v in data.items()
            ]
        )

        return (
            f"{message} | {context}"
        )