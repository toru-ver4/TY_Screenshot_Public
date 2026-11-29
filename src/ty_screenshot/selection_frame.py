"""Reusable FP16 display buffers; the float32 capture original is never modified."""
import numpy as np
from .magnifier import magnified_patch, draw_reticle


class SelectionFrame:
    def __init__(self, original):
        h,w=original.shape[:2]
        self.original=np.ones((h,w,4),np.float16)
        self.original[...,:3]=original
        self.dimmed=np.ones_like(self.original)
        # Match the old float32 darkening, then round only once to display FP16.
        self.dimmed[...,:3]=original*.30
        self.frame=np.empty_like(self.original)
        self.accent=np.array([.02,.8,.65,1],np.float16)
        self.cross=np.array([0,.8,.65,1],np.float16)

    def compose(self,selection,position,refining,handles=(),magnify=False,avoid=None):
        frame=self.frame
        h,w=frame.shape[:2]
        np.copyto(frame,self.dimmed)
        if selection is not None:
            x0,y0,x1,y1=map(int,selection)
            frame[y0:y1,x0:x1]=self.original[y0:y1,x0:x1]
            for x,y,u,v in ((x0,y0,x1,y0+2),(x0,y1-2,x1,y1),
                            (x0,y0,x0+2,y1),(x1-2,y0,x1,y1)):
                frame[max(0,y):min(h,v),max(0,x):min(w,u)]=self.accent
            if refining:
                for x,y in handles:
                    frame[max(0,y-5):min(h,y+6),max(0,x-5):min(w,x+6)]=self.accent
        if not refining or magnify:
            x,y=np.clip(np.asarray(position,dtype=int),[0,0],[w-1,h-1])
            radius,scale=12,6
            patch,cell_x,cell_y=magnified_patch(self.original,x,y,radius,scale)
            draw_reticle(patch,cell_x,cell_y,scale,self.cross)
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
