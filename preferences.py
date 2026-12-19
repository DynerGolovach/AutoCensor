"""Локальные настройки пользователя. Ключ хранится только в виде блока Windows DPAPI."""
import base64
import ctypes
import json
import os
import tempfile
from pathlib import Path


class _Blob(ctypes.Structure):
    _fields_ = [("size",ctypes.c_uint32),("data",ctypes.c_void_p)]


def _dpapi(data, decrypt=False):
    if os.name!="nt":
        raise OSError("Требуется Windows DPAPI")
    buf = ctypes.create_string_buffer(data)
    source = _Blob(len(data),ctypes.addressof(buf))
    result = _Blob()
    crypt = ctypes.windll.crypt32
    fn = crypt.CryptUnprotectData if decrypt else crypt.CryptProtectData
    if not fn(ctypes.byref(source),None,None,None,None,1,ctypes.byref(result)):
        raise ctypes.WinError()
    try:
        return ctypes.string_at(result.data,result.size)
    finally:
        ctypes.windll.kernel32.LocalFree(ctypes.c_void_p(result.data))


class Preferences:
    def __init__(self,path=None):
        self.path = path or Path(os.environ.get("LOCALAPPDATA",Path.home()))/"AutoCensor"/"settings.json"
        self.data = {}
        self.key = ""
        self.key_error = False
        try:
            data = json.loads(self.path.read_text("utf-8"))
            if isinstance(data,dict):
                self.data = data
        except (OSError,ValueError):
            pass
        if self.data.get("gemini_dpapi"):
            try:
                self.key = _dpapi(base64.b64decode(self.data["gemini_dpapi"],validate=True),True).decode()
            except (OSError,ValueError,TypeError):
                self.key_error = True

    def save(self,values,key=None):
        data = {**self.data,**values}
        if key is not None and key!=self.key:
            if key:
                data["gemini_dpapi"] = base64.b64encode(_dpapi(key.encode())).decode("ascii")
            else:
                data.pop("gemini_dpapi",None)
        if data==self.data:
            return
        self.path.parent.mkdir(parents=True,exist_ok=True)
        with tempfile.TemporaryDirectory(dir=self.path.parent) as tmp:
            pending = Path(tmp)/"settings.json"
            pending.write_text(json.dumps(data,ensure_ascii=False,indent=2),"utf-8")
            pending.replace(self.path)
        self.data = data
        if key is not None and key!=self.key:
            self.key = key
            self.key_error = False

    def restore(self,variables):
        for name,var in variables.items():
            value = self.data.get(name)
            if isinstance(value,type(var.get())) and valid(name,value):
                var.set(value)

    def layout(self,name,default):
        value = self.data.get(name)
        try:
            if name=="webcam":
                x,y,w,h = value
                if 0<=x<x+w<=1.00001 and 0<=y<y+h<=1.00001:
                    return tuple(value)
            elif isinstance(value,list) and len(value)==2:
                for enabled,x,y,width,size,count in value:
                    if not (isinstance(enabled,bool) and 0<=x<=1 and 0<=y<=1 and .15<=width<=.98
                            and isinstance(size,int) and 22<=size<=68 and isinstance(count,int) and 1<=count<=10):
                        return default
                return [list(row) for row in value]
        except (TypeError,ValueError):
            pass
        return default


def valid(name,value):
    choices = {"model_var":("base","small","medium"),"device_var":("auto","cuda","cpu"),
               "filter_var":("Только мат","Весь словарь"),"mode":("Проверить моменты","Автомонтаж и экспорт"),
               "format":("YouTube + Shorts","Только YouTube","Только Shorts")}
    if name in choices:
        return value in choices[name]
    limits = {"minutes":(1,120),"count":(1,30),"length":(10,180)}
    try:
        if name in limits:
            low,high = limits[name]
            return low<=int(value)<=high
        if name=="pause":
            n = float(value.replace(",","."))
            return n==0 or .5<=n<=10
        if name in ("open_start_var","open_end_var"):
            return 0<=float(value.replace(",","."))<=45
    except (ValueError,TypeError):
        return False
    return True
