# -*- coding: utf-8 -*-
"""给 Windows 快捷方式写入 System.AppUserModel.ID（任务栏分组身份）。

用法：
    python set_shortcut_aumid.py "C:\\path\\app.lnk" HuangDong.VideoUpdater
    python set_shortcut_aumid.py "C:\\path\\app.lnk"          # 只读，打印当前值

为什么需要：Windows 任务栏按 AppUserModelID 给窗口分组。几个都用 pythonw.exe
启动的程序如果没有各自的 AUMID，就会并进同一个图标里。进程里设置了 AUMID 之后，
快捷方式（尤其是固定到任务栏的那条）也必须是同一个值，否则固定项和运行窗口
还是两个分组。
"""

from __future__ import annotations

import ctypes
import sys
from ctypes import POINTER, byref, c_ubyte, c_ulong, c_ushort, c_void_p
from ctypes import wintypes


class GUID(ctypes.Structure):
    _fields_ = [("Data1", c_ulong),
                ("Data2", c_ushort),
                ("Data3", c_ushort),
                ("Data4", c_ubyte * 8)]


class PROPERTYKEY(ctypes.Structure):
    _fields_ = [("fmtid", GUID), ("pid", c_ulong)]


class PROPVARIANT(ctypes.Structure):
    _fields_ = [("vt", c_ushort),
                ("r1", c_ushort),
                ("r2", c_ushort),
                ("r3", c_ushort),
                ("value", c_void_p),
                ("extra", c_void_p)]


IID_IPropertyStore = GUID(0x886D8EEB, 0x8CF2, 0x4446,
                          (c_ubyte * 8)(0x8D, 0x02, 0xCD, 0xBA, 0x1D, 0xBD, 0xCF, 0x99))
PKEY_AppUserModel_ID = PROPERTYKEY(
    GUID(0x9F4C2855, 0x9F79, 0x4B39,
         (c_ubyte * 8)(0xA8, 0xD0, 0xE1, 0xD4, 0x2D, 0xE1, 0xD5, 0xF3)), 5)

GPS_READWRITE = 0x2
VT_LPWSTR = 31


def _clear_pv(pv: "PROPVARIANT") -> None:
    ole32 = ctypes.WinDLL("ole32")
    ole32.PropVariantClear.argtypes = [POINTER(PROPVARIANT)]
    ole32.PropVariantClear.restype = ctypes.c_long
    ole32.PropVariantClear(byref(pv))


def _open_store(lnk: str, writable: bool) -> c_void_p:
    # 属性存储要走 COM，线程必须先初始化，否则返回 CO_E_NOTINITIALIZED
    ctypes.windll.ole32.CoInitializeEx(None, 0x2)
    shell32 = ctypes.windll.shell32
    shell32.SHGetPropertyStoreFromParsingName.argtypes = [
        wintypes.LPCWSTR, c_void_p, ctypes.c_uint32, POINTER(GUID), POINTER(c_void_p)]
    shell32.SHGetPropertyStoreFromParsingName.restype = ctypes.c_long
    store = c_void_p()
    flags = GPS_READWRITE if writable else 0
    hr = shell32.SHGetPropertyStoreFromParsingName(
        ctypes.c_wchar_p(lnk), None, flags, byref(IID_IPropertyStore), byref(store))
    if hr != 0 or not store:
        raise OSError(f"打开快捷方式属性失败 hr=0x{hr & 0xFFFFFFFF:08x}")
    return store


def _vtable(store: c_void_p):
    return ctypes.cast(store, POINTER(POINTER(c_void_p))).contents


def read_aumid(lnk: str) -> str:
    store = _open_store(lnk, writable=False)
    vtbl = _vtable(store)
    get_value = ctypes.WINFUNCTYPE(ctypes.c_long, c_void_p, POINTER(PROPERTYKEY),
                                   POINTER(PROPVARIANT))(vtbl[5])
    release = ctypes.WINFUNCTYPE(c_ulong, c_void_p)(vtbl[2])
    pv = PROPVARIANT()
    value = ""
    try:
        if get_value(store, byref(PKEY_AppUserModel_ID), byref(pv)) == 0:
            if pv.vt == VT_LPWSTR and pv.value:
                value = ctypes.cast(pv.value, ctypes.c_wchar_p).value or ""
    finally:
        _clear_pv(pv)
        release(store)
    return value


def write_aumid(lnk: str, aumid: str) -> None:
    store = _open_store(lnk, writable=True)
    vtbl = _vtable(store)
    set_value = ctypes.WINFUNCTYPE(ctypes.c_long, c_void_p, POINTER(PROPERTYKEY),
                                   POINTER(PROPVARIANT))(vtbl[6])
    commit = ctypes.WINFUNCTYPE(ctypes.c_long, c_void_p)(vtbl[7])
    release = ctypes.WINFUNCTYPE(c_ulong, c_void_p)(vtbl[2])

    pv = PROPVARIANT()
    ole32 = ctypes.WinDLL("ole32")
    ole32.CoTaskMemAlloc.restype = c_void_p
    ole32.CoTaskMemAlloc.argtypes = [ctypes.c_size_t]

    buf = ctypes.create_unicode_buffer(aumid)
    size = ctypes.sizeof(buf)
    mem = ole32.CoTaskMemAlloc(size)
    if not mem:
        release(store)
        raise OSError("内存分配失败")
    ctypes.memmove(mem, buf, size)
    pv.vt = VT_LPWSTR
    pv.value = mem
    try:
        hr = set_value(store, byref(PKEY_AppUserModel_ID), byref(pv))
        # S_FALSE(1) 表示"值本来就是这个"，属于成功，不能当失败（重复迁移会踩到）
        if hr != 0 and hr != 1:
            raise OSError(f"写入 AUMID 失败 hr=0x{hr & 0xFFFFFFFF:08x}")
        hr = commit(store)
        if hr != 0 and hr != 1:
            raise OSError(f"保存快捷方式失败 hr=0x{hr & 0xFFFFFFFF:08x}")
    finally:
        _clear_pv(pv)
        release(store)


def main(argv: list[str]) -> int:
    if len(argv) < 2:
        print(__doc__)
        return 2
    lnk = argv[1]
    if len(argv) == 2:
        print(read_aumid(lnk))
        return 0
    write_aumid(lnk, argv[2])
    print(read_aumid(lnk))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
