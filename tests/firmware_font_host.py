#!/usr/bin/env python3
"""Exercise the actual firmware font raster and blending with a simulated TFT."""
from pathlib import Path
import tempfile, subprocess, sys
d=Path(sys.argv[1]).resolve()
s=(d/'Firmware.cpp').read_text()
band=s[s.index('class DisplayBand'):s.index('Preferences prefs;')]
glyph=s[s.index('void drawGlyph'):s.index('void txt(',s.index('void drawGlyph'))]
preamble=r'''
#include <algorithm>
#include <cassert>
#include <cstdint>
#include <cstring>
using std::max; using std::min;
#define PROGMEM
#define pgm_read_word(p) (*(p))
#include "Font.h"
constexpr uint16_t BG=0x0841, WHITE=0xFFFF;
struct Adafruit_GFX {
 Adafruit_GFX(int,int){}
 virtual void drawPixel(int16_t,int16_t,uint16_t)=0;
 virtual void fillRect(int16_t,int16_t,int16_t,int16_t,uint16_t)=0;
 virtual void fillScreen(uint16_t)=0;
 virtual void drawFastHLine(int16_t,int16_t,int16_t,uint16_t)=0;
 virtual void drawFastVLine(int16_t,int16_t,int16_t,uint16_t)=0;
};
struct {
 uint16_t data[160*128]={};
 unsigned calls=0;
 void drawRGBBitmap(int x,int y,const uint16_t* p,int w,int h){
   assert(x==0 && y>=0 && y%16==0 && y+h<=128 && h==16 && w==160);
   std::memcpy(data+y*w,p,w*h*sizeof(uint16_t));++calls;
 }
 uint16_t at(int x,int y){return data[y*160+x];}
}tft;
'''
checks=r'''
int main(){
 screen.beginBand(0);
 screen.blendRect(-1,15,2,WHITE,1);
 screen.present();
 assert(tft.at(0,15)!=BG && tft.at(0,15)!=WHITE);
 assert(tft.at(1,15)==BG && tft.at(159,15)==BG);
 screen.beginBand(16);
 screen.blendRect(159,15,2,WHITE,2);
 screen.present();
 assert(tft.at(159,16)!=BG && tft.at(159,16)!=WHITE);
 assert(tft.at(0,16)==BG);
 screen.beginBand(32);
 drawGlyph(0,32,'M'-32,WHITE,1);
 screen.present();
 int bg=0,partial=0,white=0;
 for(int y=32;y<46;y++)for(int x=0;x<7;x++){
   auto c=tft.at(x,y); if(c==BG)++bg;else if(c==WHITE)++white;else ++partial;
 }
 assert(bg>0&&partial==0&&white>0);
 screen.present();assert(tft.calls==3);
 screen.beginBand(48);
 drawGlyph(158,47,159,WHITE,2);
 screen.present();
}
'''
with tempfile.TemporaryDirectory() as t:
    temp=Path(t)
    (temp/'Arduino.h').touch()
    (temp/'test.cpp').write_text(preamble+band+glyph+checks)
    subprocess.run(['g++','-std=c++17','-Wall','-Wextra','-Werror','-I'+t,'-I'+str(d),str(temp/'test.cpp'),'-o',str(temp/'test')],check=True)
    subprocess.run([str(temp/'test')],check=True)
print('Verified real font glyph rendering, RGB565 coverage, band clipping and unchanged-frame suppression.')

