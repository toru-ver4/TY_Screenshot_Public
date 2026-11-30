"""Reusable FP16 display buffers; the float32 capture original is never modified."""
import numpy as np
from .magnifier import magnified_patch, draw_reticle
from .theme import ACCENT_LINEAR


def draw_outline(frame, rect, thickness, color):
    x0, y0, x1, y1 = rect
    h, w = frame.shape[:2]
    for l, t, r, b in ((x0,y0,x1,y0+thickness), (x0,y1-thickness,x1,y1),
                      (x0,y0,x0+thickness,y1), (x1-thickness,y0,x1,y1)):
        l, t, r, b = max(0,l), max(0,t), min(w,r), min(h,b)
        if r > l and b > t:
            frame[t:b,l:r] = color


class SelectionFrame:
    def __init__(self, original):
        h,w=original.shape[:2]
        self.original=np.ones((h,w,4),np.float16)
        self.original[...,:3]=original
        self.dimmed=np.ones_like(self.original)
        # Match the old float32 darkening, then round only once to display FP16.
        self.dimmed[...,:3]=original*.30
        self.frame=np.empty_like(self.original)

    def compose(self,selection,position,refining,handles=(),magnify=False,avoid=None,*,white=80):
        frame=self.frame
        h,w=frame.shape[:2]
        factor = white/80
        accent = np.array([*(ACCENT_LINEAR*factor), 1], np.float16)
        np.copyto(frame,self.dimmed)
        if selection is not None:
            x0,y0,x1,y1=map(int,selection)
            frame[y0:y1,x0:x1]=self.original[y0:y1,x0:x1]
            shadow = .02*factor
            draw_outline(frame, (x0-1,y0-1,x1+1,y1+1), 1, (shadow,shadow,shadow,1))
            draw_outline(frame, (x0,y0,x1,y1), 2, accent)
            if refining:
                for x,y in handles:
                    frame[max(0,y-5):min(h,y+6),max(0,x-5):min(w,x+6)]=accent
        if not refining or magnify:
            x,y=np.clip(np.asarray(position,dtype=int),[0,0],[w-1,h-1])
            radius,scale=12,6
            patch,cell_x,cell_y=magnified_patch(self.original,x,y,radius,scale)
            draw_reticle(patch,cell_x,cell_y,scale,accent)
            ph,pw=patch.shape[:2]
            # Also support very small test images without writing outside a frame.
            ph,pw=min(ph,h),min(pw,w)
            px=min(max(0,x+32),w-pw);py=min(max(0,y+32),h-ph)
            if avoid is not None:
                left,top,right,bottom=avoid
                def overlap(point):
                    a,b=point
                    return max(0,min(a+pw,right)-max(a,left))*max(0,min(b+ph,bottom)-max(b,top))
                px,py=min(((int(np.clip(a,0,w-pw)),int(np.clip(b,0,h-ph)))
                           for a in (x+32,x-32-pw) for b in (y+32,y-32-ph)),key=overlap)
            frame[py:py+ph,px:px+pw]=patch[:ph,:pw]
        return frame
