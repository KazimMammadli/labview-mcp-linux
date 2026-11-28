import sys, time
from Xlib import display, X, XK, protocol
from PIL import Image
d=display.Display(); root=d.screen().root
def win(name):
    for c in root.query_tree().children:
        try:  # windows vanish while we look at them
            for cc in c.query_tree().children:
                if (cc.get_wm_name() or '').startswith(name) and cc.get_attributes().map_state==2: return cc
        except Exception: pass
def kc(k): return d.keysym_to_keycode(XK.string_to_keysym(k))
def _key(w,code,state,press):
    t=protocol.event.KeyPress if press else protocol.event.KeyRelease
    w.send_event(t(time=X.CurrentTime,root=root,window=w,same_screen=1,child=X.NONE,root_x=0,root_y=0,event_x=50,event_y=50,state=state,detail=code),propagate=True); d.sync()
def key(w,k,state=0):
    _key(w,kc(k),state,True); time.sleep(0.03); _key(w,kc(k),state,False); time.sleep(0.08)
NAMES={' ':'space','-':'minus','.':'period','_':'underscore','/':'slash','|':'bar',';':'semicolon',':':'colon','"':'quotedbl'}
def typ(w,s):
    for ch in s:
        if ch.isupper(): key(w,ch.lower(),X.ShiftMask)
        else: key(w,NAMES.get(ch,ch))
def _btn(w,x,y,t,state=0,detail=1):
    g=w.translate_coords(root,0,0)
    w.send_event(t(time=X.CurrentTime,root=root,window=w,same_screen=1,child=X.NONE,root_x=x-g.x,root_y=y-g.y,event_x=x,event_y=y,state=state,detail=detail),propagate=True); d.sync()
def move(w,x,y,state=0): _btn(w,x,y,protocol.event.MotionNotify,state,0); time.sleep(0.03)
def click(w,x,y,b=1):
    move(w,x,y); _btn(w,x,y,protocol.event.ButtonPress,0,b); time.sleep(0.05); _btn(w,x,y,protocol.event.ButtonRelease,X.Button1Mask if b==1 else 0,b); time.sleep(0.15)
def drag(w,x1,y1,x2,y2):
    move(w,x1,y1); _btn(w,x1,y1,protocol.event.ButtonPress,0,1); time.sleep(0.05)
    for i in range(1,13): move(w,x1+(x2-x1)*i//12,y1+(y2-y1)*i//12,X.Button1Mask)
    _btn(w,x2,y2,protocol.event.ButtonRelease,X.Button1Mask,1); time.sleep(0.2)
def shot(w,path):
    g=w.get_geometry(); raw=w.get_image(0,0,g.width,g.height,X.ZPixmap,0xffffffff)
    Image.frombytes("RGB",(g.width,g.height),raw.data,"raw","BGRX").save(path)
def qdrop(w,name,x,y):
    q=None
    for _ in range(3):
        click(w,700,440); time.sleep(0.3); key(w,'space',X.ControlMask)
        for _ in range(10):
            time.sleep(0.3); q=win('Quick Drop')
            if q: break
        if q: break
    if not q: raise SystemExit('quick drop did not open')
    click(q,150,10); time.sleep(0.2); key(q,'a',X.ControlMask); key(q,'BackSpace')
    typ(q,name); time.sleep(1.0); key(q,'Return'); time.sleep(0.8); click(w,x,y); time.sleep(0.8)
FIELDS={'verb':(186,180),'vipath':(186,250),'arg1':(186,347),'arg2':(186,406),'arg3':(186,466)}
def setf(w,name,val):
    x,y=FIELDS[name]
    move(w,x,y)
    for _ in range(3):
        _btn(w,x,y,protocol.event.ButtonPress,0,1); _btn(w,x,y,protocol.event.ButtonRelease,X.Button1Mask,1); time.sleep(0.05)
    time.sleep(0.15); key(w,'BackSpace')
    if val: typ(w,val)
    key(w,'Tab'); time.sleep(0.15)
def gw(w,verb,vipath='',a1='',a2='',a3='',wait=3):
    for n,v in (('verb',verb),('vipath',vipath),('arg1',a1),('arg2',a2),('arg3',a3)): setf(w,n,v)
    key(w,'r',X.ControlMask); time.sleep(wait)

def gw_window():
    return win('Gateway.vi')

def result_png(w, path):
    raw = w.get_image(350, 155, 600, 335, X.ZPixmap, 0xffffffff)
    Image.frombytes('RGB', (600, 335), raw.data, 'raw', 'BGRX').save(path)


def popups():
    out = {}
    for t in root.query_tree().children:
        try:  # menus close while we look at them
            if t.get_attributes().map_state == 2:
                out[t.id] = t
        except Exception:
            pass
    return out


def newpop(before, wait=1.0):
    time.sleep(wait)
    return [t for i, t in popups().items() if i not in before]


def hover(w, x, y):
    for yy in (y - 6, y - 2, y):
        move(w, x, yy); time.sleep(0.12)


def save_png(w, path):
    g = w.get_geometry(); raw = w.get_image(0, 0, g.width, g.height, X.ZPixmap, 0xffffffff)
    Image.frombytes("RGB", (g.width, g.height), raw.data, "raw", "BGRX").save(path)
if __name__=='__main__': exec(sys.argv[1])
