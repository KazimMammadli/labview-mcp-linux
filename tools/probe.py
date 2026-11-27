from lvgui import *
from PIL import ImageDraw
def wins():
    s=set()
    for c in root.query_tree().children:
        for cc in [c]+list(c.query_tree().children):
            try:
                if cc.get_attributes().map_state==2: s.add(cc.id)
            except Exception: pass
    return s
def probe(b,pts,out,approach=(-30,0)):
    rows=[]
    for x,y in pts:
        base=wins(); move(b,x+approach[0],y+approach[1]); time.sleep(0.15); move(b,x,y); time.sleep(1.1)
        img=None
        for i in wins()-base:
            w=d.create_resource_object('window',i); g=w.get_geometry()
            if g.width<300 and g.height<40:
                raw=w.get_image(0,0,g.width,g.height,X.ZPixmap,0xffffffff); img=Image.frombytes('RGB',(g.width,g.height),raw.data,'raw','BGRX')
        rows.append(('%d,%d'%(x,y),img))
    o=Image.new('RGB',(300,16*len(rows)),'white'); dr=ImageDraw.Draw(o)
    for k,(t,im) in enumerate(rows):
        dr.text((2,k*16+2),t,fill='black')
        if im: o.paste(im.crop((0,0,min(im.width,220),16)),(70,k*16))
    o.save(out)
