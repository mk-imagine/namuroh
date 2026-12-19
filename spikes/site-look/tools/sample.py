"""Sample colors from the reference paintings (not in the repo; their license
is unchecked). Run in Docker, never on the host:
  docker run --rm -v <images>:/img:ro -v $PWD/tools:/t:ro python:3.12-slim \\
    sh -c "pip install -q Pillow && python /t/sample.py"
Part 1: regions, scored (median of the top fraction by the score).
Part 2: the most saturated pixels of each hue family, whole image."""
from PIL import Image
import colorsys, statistics as st
def hx(c): return '#%02x%02x%02x'%tuple(int(v) for v in c[:3])
def med(px): return tuple(st.median(p[i] for p in px) for i in range(3))
scores={
 'red':lambda r,g,b: r-(g+b)/2,
 'green':lambda r,g,b: g-(r+b)/2,
 'teal':lambda r,g,b: (g+b)/2-r,
 'blue':lambda r,g,b: b-(r+g)/2,
 'dark':lambda r,g,b: -(r+g+b),
 'light':lambda r,g,b: (r+g+b),
 'mid':lambda r,g,b: -abs((r+g+b)/3-150),
}
def region(im,box,score,top=0.08):
    px=list(im.crop(box).get_flattened_data())
    px.sort(key=lambda p: scores[score](*p),reverse=True)
    return hx(med(px[:max(1,int(len(px)*top))]))
jobs={'5.jpg':[
 ('paper (open sky, upper left)',(120,200,330,330),'mid',0.5),
 ('paper (mid field)',(250,950,420,1050),'mid',0.5),
 ('seal, lower (under signature)',(375,355,420,400),'red',0.15),
 ('seal, upper right',(640,135,675,170),'red',0.15),
 ('calligraphy ink',(560,60,660,320),'dark',0.03),
 ('distant mountain wash',(520,540,620,620),'dark',0.3),
 ('scholar robe (blue-gray)',(315,1215,345,1290),'teal',0.3),
 ('rock wash, lower left (stone blue-green)',(80,1300,260,1500),'teal',0.1),
 ('rock wash, lower right',(560,1350,780,1600),'teal',0.1),
 ('pine needles',(440,820,620,1000),'dark',0.1),
 ('pine trunk (ochre)',(510,900,550,1200),'red',0.2),
 ('mat border',(10,900,40,1100),'light',0.5),
],'6.jpg':[
 ('silk (calligraphy field)',(830,300,1080,420),'mid',0.5),
 ('silk (lower meadow)',(600,1500,800,1600),'light',0.5),
 ('cloud band',(30,800,330,880),'light',0.3),
 ('malachite ridge (center)',(560,380,800,560),'green',0.1),
 ('malachite ridge (left)',(0,580,250,800),'green',0.1),
 ('azurite peak (right)',(950,460,1060,560),'blue',0.1),
 ('azurite peak (left)',(430,520,520,620),'blue',0.1),
 ('azurite mineral dots, anywhere',(0,350,1093,1900),'teal',0.005),
 ('red strap (gold chest)',(500,1030,560,1130),'red',0.1),
 ('rooster comb',(590,1360,620,1395),'red',0.2),
 ('calligraphy ink',(170,30,830,290),'dark',0.02),
 ('trunk bark',(780,1200,860,1500),'dark',0.3),
 ('gold chest',(450,1100,620,1240),'mid',0.3),
]}
for name,js in jobs.items():
    im=Image.open('/img/'+name).convert('RGB'); print(name)
    for label,box,sc,top in js: print(f'  {region(im,box,sc,top)}  {label} box={box} by={sc}')

# --- part 2 ---
S = {'red':lambda r,g,b: r-(g+b)/2,'green':lambda r,g,b: g-(r+b)/2,'teal':lambda r,g,b: (g+b)/2-r,'blue':lambda r,g,b: b-(r+g)/2}
for name in ['5.jpg','6.jpg']:
    im=Image.open('/img/'+name).convert('RGB'); px=list(im.get_flattened_data())
    for k,f in S.items():
        s=sorted(px,key=lambda p:f(*p),reverse=True)
        for t in (0.0005,0.003):
            n=int(len(s)*t); print(name,k,t,hx(med(s[:n])))
    # where are the top red pixels in 5?
    if name=='5.jpg':
        w=im.width; idx=sorted(range(len(px)),key=lambda i:S['red'](*px[i]),reverse=True)[:400]
        xs=[i%w for i in idx]; ys=[i//w for i in idx]; print(' red loc median',st.median(xs),st.median(ys))
