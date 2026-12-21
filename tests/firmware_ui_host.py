#!/usr/bin/env python3
"""Host contract tests using the real firmware's navigation, scheduler and rendering code."""
from pathlib import Path
import argparse, subprocess, tempfile
parser=argparse.ArgumentParser()
parser.add_argument('source',type=Path)
args=parser.parse_args()
fw=args.source.read_text(encoding="utf-8")
def section(a,b):
    return fw[fw.index(a):fw.index(b,fw.index(a))]
struct=r'''
#include <algorithm>
#include <cassert>
#include <cstdint>
#include <string>
#include <vector>
using std::max;
struct String:std::string{
  using std::string::string;
  String(const std::string& s):std::string(s){}
  String(int v):std::string(std::to_string(v)){}
  String(unsigned v):std::string(std::to_string(v)){}
  bool isEmpty()const{return empty();}
};
enum Panel {HOME,MENU,DIAG,TEST,CONTROL,SERVERS,SIGNAL,LOG_MENU,LOCAL_LOG,REMOTE_LOG,CONFIRM};
enum class CheckResult { Pending, Passed, Failed };
Panel page=HOME;
int cursor=0,diagIndex=-1,batch=-1,encoderRemainder=0,menuCursor=0,journalCursor=0,controlCursor=0;
String pendingLog,shownLog,banner,pendingCommand,active,notices[30],routerLines[16],reasons[5],lastReply;
CheckResult checks[5];
const char* labels[]={"Роутер","Интернет WAN","Podkop","sing-box","Активный сервер"};
bool logLoading=false,wantNodes=false,wantBatch=false,wantStatus=false;
bool ready=true,busy=false,repaint=false,podkop=true,box=true,autostart=true,ap=false,wasWifi=true;
unsigned nlines=0,nnotes=0,nnodes=0,lastStatus=0,lastNodes=0;
int rssi=-50;
constexpr int GRAY=0,BORDER=1,ST77XX_CYAN=2,ST77XX_WHITE=3,ST77XX_GREEN=4,ST77XX_YELLOW=5,ST77XX_RED=6;
constexpr int MUTED_TEXT=7,SELECTED_BG=8,PANEL_BG=9,UI_FONT_ADVANCE=7;
struct Node{String name;int ms=-2;unsigned measuredAt=0;};Node nodes[32];
struct Wifi{String SSID(){return "TEST";} String BSSIDstr(){return "00:00:00:00:00:00";}} WiFi;
struct Display{
  int width(){return 160;}
  void fillRoundRect(int x,int y,int w,int h,int,int){assert(x>=0&&y>=0&&x+w<=160&&y+h<=128);}
  void drawRoundRect(int x,int y,int w,int h,int rad,int c){fillRoundRect(x,y,w,h,rad,c);}
  void fillRect(int x,int y,int w,int h,int c){fillRoundRect(x,y,w,h,0,c);}
  void drawFastHLine(int x,int y,int w,int c){fillRect(x,y,w,1,c);}
  void drawFastVLine(int x,int y,int h,int c){fillRect(x,y,1,h,c);}
} screen;
std::vector<String> visible,sent;
void txt(int x,int y,const String& s,int=0,int scale=1,int=150){assert(x>=0&&y>=0&&x<160&&y+14*scale<=128);visible.push_back(s);}
int glyphCount(const String& s){return s.size();}
String fitName(const String& s,int){return s;}
void endAP(){ap=false;}
void drawSetup(){}
void note(String){}
void acceptReply(){}
void stepDone(bool,const String& why){lastReply=why;diagIndex=-1;}
bool request(String s,bool=false){if(busy)return false;sent.push_back(s);busy=true;return true;}
'''
test=r'''
int main(){
  freshPage(MENU);cursor=2;selectItem();assert(page==SERVERS&&cursor==0&&wantNodes);
  backPage();assert(page==MENU&&cursor==2&&!wantNodes);
  cursor=4;selectItem();assert(page==LOG_MENU);
  cursor=1;busy=true;selectItem();assert(page==REMOTE_LOG&&shownLog=="op=proxylog"&&logLoading);
  renderFrame(0);assert(std::find(visible.begin(),visible.end(),"Журнал Подкопа")!=visible.end());
  assert(std::find(visible.begin(),visible.end(),"Загрузка...")!=visible.end());
  background(0);assert(sent.empty()&&pendingLog=="op=proxylog");
  busy=false;background(0);assert(sent.back()=="op=proxylog"&&pendingLog.empty());
  logLoading=false;visible.clear();renderFrame(0);
  assert(std::find(visible.begin(),visible.end(),"Нет записей")!=visible.end());
  assert(std::find(visible.begin(),visible.end(),"Запрос...")==visible.end());
  backPage();assert(page==LOG_MENU&&cursor==1);
  cursor=2;selectItem();assert(page==REMOTE_LOG&&shownLog=="op=routerlog");backPage();
  assert(page==LOG_MENU&&cursor==2&&pendingLog.empty());
  backPage();assert(page==MENU&&cursor==4);
  cursor=0;selectItem();assert(page==DIAG);
  selectItem();assert(page==TEST&&diagIndex==0);
  busy=false;background(0);assert(sent.back()=="op=status");
  backPage();assert(page==DIAG&&diagIndex==-1);
  backPage();assert(page==MENU&&cursor==0);
  cursor=1;selectItem();assert(page==CONTROL&&wantStatus);
  busy=false;background(0);assert(sent.back()=="op=status"&&!wantStatus);
  busy=false;cursor=2;selectItem();assert(page==CONFIRM);
  backPage();assert(page==CONTROL&&cursor==2);
  backPage();assert(page==MENU&&cursor==1);
  backPage();assert(page==HOME);
}
'''
code=struct+section('void freshPage(', 'void setState(')+section('void startDiag(', 'void parseNodes(')+section('void background(', 'constexpr uint16_t MUTED_TEXT')+section('const char* title(', 'void draw()')+section('void selectItem(', 'void setup()')+test
with tempfile.TemporaryDirectory() as d:
    src=Path(d)/'ui.cpp'
    src.write_text(code, encoding="utf-8")
    bin=Path(d)/'ui'
    subprocess.run(['g++','-std=c++17','-Wall','-Wextra','-Werror',str(src),'-o',str(bin)],check=True)
    subprocess.run([str(bin)],check=True)
print('UI navigation, journal scheduling, empty state and diagnostics scenarios passed.')

