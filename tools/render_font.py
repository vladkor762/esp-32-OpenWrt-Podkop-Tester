#!/usr/bin/env python3
"""Rasterize DejaVu Sans Mono once for the TFT. Pillow is only a development dependency."""
from PIL import Image, ImageDraw, ImageFont
from pathlib import Path
import argparse
import re
p=argparse.ArgumentParser()
p.add_argument("--font",default="/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf")
p.add_argument("--output",default="Font.h",type=Path)
p.add_argument("--preview",type=Path)
p.add_argument("--before",type=Path)
a=p.parse_args()
font=ImageFont.truetype(a.font,12)
chars=''.join(map(chr,range(32,127)))+''.join(map(chr,range(0x410,0x450)))+'Ёё'
W,H,BASE=7,14,11
bitmaps={}
metrics={}
for c in chars:
    # Render with the same original left bearing and baseline for every cell.
    full=Image.new('L',(17,22))
    ImageDraw.Draw(full).text((4,4+BASE),c,font=font,fill=255,anchor='ls')
    active=full.point(lambda p:p if p>=43 else 0)
    box=active.getbbox()
    if box:
        # Й can bear an accent 1 px above the shared baseline window.
        top=min(4,box[1])
        if box[3]>top+H: top=box[3]-H
        assert top<=box[1] and box[3]<=top+H,(c,box)
        ink=full.crop((box[0],top,box[2],top+H))
        # Account for occasional 8-pixel-wide hinted glyph, not a crop.
        if ink.width>W:
            metrics[c]=ink.width
            ink=ink.resize((W,H),Image.Resampling.BOX)
        raster=Image.new('L',(W,H))
        raster.paste(ink,(min(max(0,box[0]-4),W-ink.width),0))
    else:
        assert c==' '
        raster=Image.new('L',(W,H))
    quant=lambda x: min(3,(x+42)//85)
    rows=[sum(quant(raster.getpixel((x,y)))<<(2*x) for x in range(W)) for y in range(H)]
    assert c==' ' or max(rows)>0, repr(c)
    if c.isalnum():
        assert sum(1 for val in raster.tobytes() if val>=128)>=7, (c,rows)
    bitmaps[c]=rows
assert len(bitmaps)==161
assert bitmaps['Ё']!=bitmaps['Е'] and bitmaps['ё']!=bitmaps['е']
assert bitmaps['0']!=bitmaps['O'] and bitmaps['B']!=bitmaps['8']
a.output.write_text('#pragma once\n#include <Arduino.h>\n\n// TFT raster glyphs from DejaVu Sans Mono; see FONT-LICENSE.txt.\n// Seven 2-bit coverage values per row, least significant pair at the left.\nconstexpr int UI_FONT_HEIGHT=14, UI_FONT_ADVANCE=7;\nstatic const uint16_t testerToolFont[161][UI_FONT_HEIGHT] PROGMEM={\n'+'\n'.join('  {'+','.join(f'0x{x:04x}' for x in rows)+'}, // U+'+format(ord(c),'04X') for c,rows in bitmaps.items())+'\n};\n')
if a.preview:
    copies=2 if a.before else 1
    im=Image.new('RGB',(160*copies,128),(8,8,8))
    def fill_rect(x,y,w,h,c): ImageDraw.Draw(im).rectangle((x,y,x+w-1,y+h-1),fill=c)
    old={}
    if a.before:
        for c,rows in zip(chars,re.findall(r'\{7,((?:\d+,){13}\d+)\}',a.before.read_text())):
            old[c]=list(map(int,rows.split(',')))
        assert len(old)==161
    menu=['Диагностика сети','Управление Подкопом','Серверы','Уровень сигнала','Журнал']
    for i,bitmap in enumerate([old,bitmaps] if old else [bitmaps]):
        x0=i*160
        def put_text(x,y,s,fg,bg):
            for j,c in enumerate(s):
                for yy,row in enumerate(bitmap[c]):
                    for xx in range(W):
                        coverage=((row>>xx)&1)*3 if bitmap is old else (row>>(2*xx))&3
                        if coverage:
                            im.putpixel((x0+x+j*W+xx,y+yy),tuple((f*coverage+b*(3-coverage)+1)//3 for f,b in zip(fg,bg)))
        bg=(8,8,8); hi=(24,56,107); cyan=(0,255,255); white=(255,255,255)
        put_text(5,2,'Меню',cyan,bg)
        fill_rect(x0,15,160,1,(49,85,189))
        for idx, label in enumerate(menu):
            y=18+18*idx
            if idx==0:
                fill_rect(x0+3,y,153,17,hi)
                fill_rect(x0+5,y+4,2,9,cyan)
            put_text(10,y+1,label,white,hi if idx==0 else bg)
        put_text(5,110,'Назад',(189,190,189),bg)
    im.resize((im.width*4,im.height*4),Image.Resampling.NEAREST).save(a.preview)
print(f'{len(bitmaps)} glyphs, verified accents and nonblank letter strokes; wide glyphs reduced: {metrics}')

