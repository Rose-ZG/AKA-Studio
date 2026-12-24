"""Native, offline model viewport. Loaded only when the structure page opens."""
from pathlib import Path
import ctypes as ct
from PySide6.QtGui import QImage

class Surface:
    def __init__(self):
        lib=ct.CDLL(str(Path(__file__).resolve().parent/'native'/'rover.dll'))
        self.draw=lib.draw_rover
        self.draw.argtypes=[ct.c_int]*2+[ct.c_void_p]*3+[ct.c_float]*5+[ct.c_int,ct.c_float]
        self.draw.restype=None
        self.shape=None

    def render(self,w,h,yaw,pitch,zoom,t,spread,selected=-1,grip=-1.):
        if not (0<w<=4096 and 0<h<=4096):
            raise ValueError('Invalid model dimensions')
        if self.shape!=(w,h):
            self.frame=QImage(w,h,QImage.Format_ARGB32)
            if self.frame.isNull():raise MemoryError()
            self.data=(ct.c_ubyte*(w*h*4)).from_buffer(self.frame.bits())
            self.hits=(ct.c_uint8*(w*h))()
            self.depth=(ct.c_float*(w*h))()
            self.shape=w,h
        self.draw(w,h,self.data,self.hits,self.depth,yaw,pitch,zoom,t,spread,selected,grip)
        return self.frame
