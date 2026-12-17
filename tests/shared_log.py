"""Append to a log that several fixture processes share. Appending is not atomic on Windows."""
import os
import time


def append_line(path, line):
    lock = f'{path}.lock'
    while True:
        try:
            os.close(os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY))
            break
        except (FileExistsError, PermissionError):  # Windows reports a lock that is being deleted as a permission error
            time.sleep(0.01)
    try:
        with open(path, 'a', encoding='utf-8', newline='\n') as stream:
            stream.write(line + '\n')
    finally:
        os.unlink(lock)
