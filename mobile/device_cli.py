"""移动端脚本共同的进程退出约定，不初始化设备或音频依赖。"""
from collections.abc import Callable
from subprocess import SubprocessError


def run_device_cli(action: Callable[[], int]) -> int:
    """保留命令返回码，用户取消返回 130，已知设备及参数异常返回 1。"""
    try:
        return action()
    except KeyboardInterrupt:
        return 130
    except (OSError, SubprocessError, ValueError, IndexError) as exc:
        print(f"设备任务失败 ({type(exc).__name__})")
        return 1
