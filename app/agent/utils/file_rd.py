import json
from pathlib import Path

import aiofiles


class FileRD:

    async def write_(self, path: Path,content:dict[str, str | bool]):
        async with aiofiles.open(path, 'a') as f:
            await f.write(json.dumps(content)+"\n")

    async def read(self,log:Path, offset:int, is_line:bool = False):
        # 文件路径存在性判断
        if log.exists():
            for path in sorted(log.rglob("train.txt")):
                async with aiofiles.open(path, 'r') as f:
                    await f.seek(offset)
                    if is_line:
                        lines = []
                        while True:
                            line_start = await f.tell()
                            line = await f.readline()

                            # 最后一行可能尚未写完，留到下次读取
                            if not line.endswith("\n"):
                                await f.seek(line_start)
                                break

                            lines.append(line.rstrip("\r\n"))
                        return lines, await f.tell()
                    else:
                        content = await f.read()
                    return content
        return ([], offset) if is_line else ""