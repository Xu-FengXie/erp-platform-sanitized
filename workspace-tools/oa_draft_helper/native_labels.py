import asyncio


def find_labels(bounds: tuple[int, int, int, int], label: str) -> list[tuple[int, int]]:
    from PIL import ImageGrab
    from winrt.windows.globalization import Language
    from winrt.windows.graphics.imaging import BitmapPixelFormat, SoftwareBitmap
    from winrt.windows.media.ocr import OcrEngine
    from winrt.windows.storage.streams import Buffer

    left, top, right, bottom = bounds
    target = "".join(label.split())

    async def recognize() -> list[tuple[int, int]]:
        if right <= left or bottom <= top:
            return []
        engine = OcrEngine.try_create_from_language(Language("zh-Hans-CN"))
        if engine is None:
            raise RuntimeError("Windows 缺少简体中文文字识别组件。")
        with ImageGrab.grab(bbox=bounds, all_screens=True) as original:
            image = original.resize((original.width * 2, original.height * 2)).convert("RGBA")
        payload = image.tobytes("raw", "BGRA")
        buffer = Buffer(len(payload))
        buffer.length = len(payload)
        memoryview(buffer)[:] = payload
        bitmap = SoftwareBitmap.create_copy_from_buffer(
            buffer, BitmapPixelFormat.BGRA8, image.width, image.height,
        )
        try:
            reading = await engine.recognize_async(bitmap)
        finally:
            bitmap.close()
        points = []
        for line in reading.lines:
            words = list(line.words)
            for start in range(len(words)):
                text = ""
                for end in range(start, len(words)):
                    text += "".join(words[end].text.split())
                    if not target.startswith(text):
                        break
                    if text == target:
                        first, last = words[start].bounding_rect, words[end].bounding_rect
                        points.append((left + int((first.x + last.x + last.width) / 4),
                                       top + int((first.y + first.height / 2) / 2)))
                        break
        return points

    return asyncio.run(recognize())
