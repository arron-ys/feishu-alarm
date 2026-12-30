"""Bounded offline OCR worker. No screenshots or recognition results in temp files."""
import multiprocessing as mp
import time


def normalized(rows, width, height):
    from scripts.feishu_vision import Label
    result = []
    for points, text, score in rows or []:
        if len(points) != 4 or not isinstance(text, str):
            continue
        x = sum(float(p[0]) for p in points) / (4 * width)
        y = sum(float(p[1]) for p in points) / (4 * height)
        if 0 < x < 1 and 0 < y < 1 and .85 <= float(score) <= 1:
            result.append(Label(text.strip(), x, y, float(score)))
    return result


def worker(connection, png):
    try:
        import os
        import sys
        if sys.stdout is None:
            sys.stdout = open(os.devnull, "w")
        if sys.stderr is None:
            sys.stderr = open(os.devnull, "w")
        from rapidocr_onnxruntime import RapidOCR
        reader = RapidOCR(intra_op_num_threads=2, inter_op_num_threads=1)
        rows, _ = reader(png)
        connection.send(normalized(rows, int.from_bytes(png[16:20], "big"), int.from_bytes(png[20:24], "big")))
    except Exception:
        connection.send([])
    finally:
        connection.close()


def recognize(png, timeout):
    if timeout <= 0 or len(png) < 24:
        return []
    end = time.monotonic() + timeout
    context = mp.get_context("spawn")
    reader, writer = context.Pipe(duplex=False)
    child = context.Process(target=worker, args=(writer, png), daemon=True)
    try:
        child.start()
        writer.close()
        if reader.poll(max(0, end - time.monotonic())):
            result = reader.recv()
            if time.monotonic() < end:
                return result
    except (OSError, EOFError, RuntimeError):
        pass
    finally:
        reader.close()
        writer.close()
        if child.pid:
            if child.is_alive():
                child.terminate()
            child.join(.25)
    return []
