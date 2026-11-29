"""Nearest-neighbour magnification and a reticle that leaves the sampled pixel intact."""
import numpy as np


def magnified_patch(source, x, y, radius, scale):
    """Return an enlarged crop and the top-left corner of its sampled cell."""
    height, width = source.shape[:2]
    left, top = max(0, x-radius), max(0, y-radius)
    right, bottom = min(width, x+radius+1), min(height, y+radius+1)
    patch = np.repeat(np.repeat(source[top:bottom, left:right],scale,axis=0),scale,axis=1)
    return patch, (x-left)*scale, (y-top)*scale


def draw_reticle(patch, x, y, size, colour):
    """Outline the cell and add short crosshair ticks outside it."""
    height,width = patch.shape[:2]
    right,bottom = x+size,y+size
    cx,cy = x+size//2,y+size//2
    tick = max(2,size//2)
    for left,top,end_x,end_y in (
        (x-1,y-1,right+1,y), (x-1,bottom,right+1,bottom+1),
        (x-1,y,x,bottom), (right,y,right+1,bottom),
        (cx,y-tick-1,cx+1,y), (cx,bottom,cx+1,bottom+tick+1),
        (x-tick-1,cy,x,cy+1), (right,cy,right+tick+1,cy+1),
    ):
        left,top,end_x,end_y = max(0,left),max(0,top),min(width,end_x),min(height,end_y)
        if left < end_x and top < end_y:
            patch[top:end_y,left:end_x] = colour
