"""نسخة مبسطة من audio_separator.separator.uvr_lib_v5.device_utils — التصدير على البروسيسور بس."""
from contextlib import nullcontext


def autocast_disabled(device):
    return nullcontext()


def should_fallback_to_cpu_for_complex_ops(device):
    return False
