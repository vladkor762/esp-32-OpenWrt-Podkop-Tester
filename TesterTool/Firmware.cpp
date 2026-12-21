#include <Arduino.h>
#include <WiFi.h>
#include <WiFiClientSecure.h>
#include <HTTPClient.h>
#include <WebServer.h>
#include <Preferences.h>
#include <ArduinoJson.h>
#include <SPI.h>
#include <Adafruit_GFX.h>
#include <Adafruit_ST7735.h>
#include <time.h>
#include <sys/time.h>
#include "Font.h"

constexpr int A=0,B=1,ENTER=3,BACK=4,CLK=6,MOSI_PIN=7,CS=10,RST=5,DC=20;
constexpr unsigned MAX_NETS=6, MAX_NODES=32;
constexpr int PER_STEP=4; // One V635A detent produces four quadrature transitions.
constexpr int GRAY=0x8494, BG=0x0883, BORDER=0x29A8;
Adafruit_ST7735 tft(&SPI,CS,DC,RST);

// Render 16 rows at a time: the TFT receives finished pixels, never a blank frame.
class DisplayBand final : public Adafruit_GFX {
 public:
  static constexpr int W=160,H=128,ROWS=16,COUNT=H/ROWS;
  DisplayBand():Adafruit_GFX(W,H){}
  void beginBand(int y){top=y;fillScreen(BG);}
  void drawPixel(int16_t x,int16_t y,uint16_t color) override {
    if(x>=0&&x<W&&y>=top&&y<top+ROWS)pixels[(y-top)*W+x]=color;
  }
  void fillRect(int16_t x,int16_t y,int16_t w,int16_t h,uint16_t color) override {
    const int left=max(0,int(x)), right=min(int(W),int(x)+w);
    const int first=max(top,int(y)), last=min(top+ROWS,int(y)+h);
    if(right<=left||last<=first)return;
    for(int row=first;row<last;row++){
      uint16_t* dst=pixels+(row-top)*W+left;
      for(int col=left;col<right;col++)*dst++=color;
    }
  }
  bool intersectsBand(int y,int h) const {return y<top+ROWS&&y+h>top;}
  void blendRect(int x,int y,int size,uint16_t foreground,unsigned coverage){
    if(coverage==3){fillRect(x,y,size,size,foreground);return;}
    const int left=max(0,x), right=min(int(W),x+size);
    const int first=max(top,y), last=min(top+ROWS,y+size);
    if(right<=left||last<=first)return;
    const unsigned inverse=3-coverage;
    const unsigned fr=(foreground>>11)*coverage, fg=((foreground>>5)&63)*coverage, fb=(foreground&31)*coverage;
    for(int row=first;row<last;row++){
      uint16_t* dst=pixels+(row-top)*W+left;
      for(int col=left;col<right;col++,dst++){
        const unsigned bg=*dst;
        const unsigned r=(fr+(bg>>11)*inverse+1)/3;
        const unsigned g=(fg+((bg>>5)&63)*inverse+1)/3;
        const unsigned b=(fb+(bg&31)*inverse+1)/3;
        *dst=uint16_t((r<<11)|(g<<5)|b);
      }
    }
  }
  void drawFastHLine(int16_t x,int16_t y,int16_t w,uint16_t c) override {fillRect(x,y,w,1,c);}
  void drawFastVLine(int16_t x,int16_t y,int16_t h,uint16_t c) override {fillRect(x,y,1,h,c);}
  void fillScreen(uint16_t c) override {
    for(auto& px:pixels)px=c;
  }
  void present(){
    const int i=top/ROWS;
    uint32_t hash=2166136261u;
    for(auto px:pixels)hash=(hash^px)*16777619u;
    if((sent&(1u<<i))&&hashes[i]==hash)return;
    tft.drawRGBBitmap(0,top,pixels,W,ROWS);
    hashes[i]=hash;
    sent|=1u<<i;
  }
 private:
  int top=0;
  uint16_t pixels[W*ROWS];
  uint32_t hashes[COUNT]={};
  unsigned sent=0;
};
DisplayBand screen;
Preferences prefs;
WebServer web(80);
struct Profile { String ssid,pass,url,token,cert; };
Profile nets[MAX_NETS]; unsigned nnet=0; int net=-1, nextNet=0;
String apPass, notices[30], routerLines[16];
unsigned nnotes=0,nlines=0;
bool ap=false, repaint=true, wasWifi=false, health=false;
uint32_t apUntil=0, attemptAt=0, lastSample=0, lastPaint=0, lastStatus=0, lastNodes=0;
int rssi=0;
volatile int32_t turns=0;
volatile uint8_t prevAB=0;
portMUX_TYPE mux=portMUX_INITIALIZER_UNLOCKED;
const int8_t delta[16]={0,-1,1,0,1,0,0,-1,-1,0,0,1,0,1,-1,0};
void ARDUINO_ISR_ATTR rotateInput(){
  uint8_t ab=(digitalRead(A)<<1)|digitalRead(B);
  portENTER_CRITICAL_ISR(&mux);
  turns+=delta[(prevAB<<2)|ab]; prevAB=ab;
  portEXIT_CRITICAL_ISR(&mux);
}
struct Button {
  int pin; bool raw=HIGH, stable=HIGH, longSent=false;
  uint32_t t=0, down=0;
  void begin(){pinMode(pin, INPUT_PULLUP);raw=stable=digitalRead(pin);}
  int poll(uint32_t now,bool hold){
    bool v=digitalRead(pin);
    if(v!=raw){raw=v;t=now;}
    if(v!=stable && now-t>=22){
      stable=v;
      if(stable==LOW){down=now;longSent=false;if(!hold)return 1;}
      else if(hold&&!longSent)return 1;
    }
    if(hold&&stable==LOW&&!longSent&&now-down>=3000){
      longSent=true;return 2;
    }
    return 0;
  }
};
Button enter{ENTER}, back{BACK};

enum Panel {HOME,MENU,DIAG,TEST,CONTROL,SERVERS,SIGNAL,LOG_MENU,LOCAL_LOG,REMOTE_LOG,CONFIRM};
Panel page=HOME; int cursor=0, diagIndex=-1, batch=-1, encoderRemainder=0;
int menuCursor=0,journalCursor=0,controlCursor=0;
enum class CheckResult { Pending, Passed, Failed };
CheckResult checks[5];
const char* labels[]={"Роутер","Интернет WAN","Podkop","sing-box","Активный сервер"};
String reasons[5], active, banner, pendingCommand;
struct Node {String name;int ms=-2;uint32_t measuredAt=0;};
Node nodes[MAX_NODES]; unsigned nnodes=0;
bool podkop=false, box=false, autostart=false, ready=false, busy=false;
String pendingLog, shownLog;
bool logLoading=false, wantNodes=false, wantBatch=false, wantStatus=false;


// One background task owns HTTP/TLS. It never writes UI state.
struct Job {char url[180], token[72], cert[2500], op[110];bool post;uint32_t gen;};
struct Answer {char op[110],body[4900];int code;uint32_t gen;};
QueueHandle_t inputQ, replyQ;
uint32_t generation=0;
static Job workJob, sendJob;
static Answer workReply, incoming;
class ReplyBuffer : public Stream {
 public:
  char* data; size_t len=0, cap;
  ReplyBuffer(char* d,size_t c):data(d),cap(c){data[0]=0;}
  size_t write(uint8_t v) override { return write(&v,1); }
  size_t write(const uint8_t* src,size_t n) override {
    if(n>=cap-len)return 0;
    memcpy(data+len,src,n);len+=n;data[len]=0;return n;
  }
  int available() override{return 0;}
  int read() override{return -1;}
  int peek() override{return -1;}
  void flush() override{}
};
void networkWorker(void*){
  for(;;){
    if(xQueueReceive(inputQ,&workJob,portMAX_DELAY)!=pdTRUE)continue;
    memset(&workReply,0,sizeof(workReply));
    strlcpy(workReply.op,workJob.op,sizeof(workReply.op));
    workReply.gen=workJob.gen;
    WiFiClientSecure client;
    HTTPClient http;
    client.setCACert(workJob.cert);
    client.setHandshakeTimeout(5);
    http.setConnectTimeout(3500);
    // The active probe reads inventory twice; each local backend call can take up to 6 s.
    const bool activeProbe=strcmp(workJob.op,"op=active")==0;
    const bool serverProbe=strncmp(workJob.op,"op=delay&id=",12)==0;
    http.setTimeout(workJob.post?26000:activeProbe?22000:serverProbe?15000:8500);
    String url=String(workJob.url)+"?"+workJob.op;
    if(http.begin(client,url)){
      http.setFollowRedirects(HTTPC_DISABLE_FOLLOW_REDIRECTS);
      http.addHeader("Authorization",String("Bearer ")+workJob.token);
      workReply.code=workJob.post ? http.POST("") : http.GET();
      if(workReply.code>0){ReplyBuffer dst(workReply.body,sizeof(workReply.body));if(http.writeToStream(&dst)<0)workReply.body[0]=0;}
      http.end();
    }
    xQueueSend(replyQ,&workReply,portMAX_DELAY);
  }
}
bool request(String op,bool post=false){
  if(ap||busy||net<0||WiFi.status()!=WL_CONNECTED||nets[net].url.isEmpty())return false;
  const Profile& p=nets[net];
  memset(&sendJob,0,sizeof(sendJob));
  strlcpy(sendJob.url,p.url.c_str(),sizeof(sendJob.url));
  strlcpy(sendJob.token,p.token.c_str(),sizeof(sendJob.token));
  strlcpy(sendJob.cert,p.cert.c_str(),sizeof(sendJob.cert));
  strlcpy(sendJob.op,op.c_str(),sizeof(sendJob.op));
  sendJob.post=post;sendJob.gen=generation;
  busy=xQueueSend(inputQ,&sendJob,0)==pdTRUE;
  return busy;
}
void note(const String& s){
  String stamp;
  time_t t=time(nullptr); struct tm lt;
  if(t>1700000000&&localtime_r(&t,&lt)){char a[12];strftime(a,sizeof(a),"%H:%M:%S",&lt);stamp=a;}
  else stamp=String(millis()/1000)+"s";
  for(int i=min(nnotes,29u);i>0;--i)notices[i]=notices[i-1];
  notices[0]=stamp+" "+s;
  if(nnotes<30)++nnotes;
}
String h(const String& s){
  String out;
  for(unsigned i=0;i<s.length();i++){
    switch(s[i]){case '&':out+="&amp;";break;case '<':out+="&lt;";break;case '>':out+="&gt;";break;case '"':out+="&quot;";break;case '\'':out+="&#39;";break;default:out+=s[i];}
  }
  return out;
}
bool validUrl(const String& url){
  if(!url.startsWith("https://")||url.length()>150)return false;
  int p=url.indexOf('/',8);
  if(p<0||url.substring(p)!="/cgi-bin/testertool")return false;
  String host=url.substring(8,p);int colon=host.indexOf(':');
  if(colon<0||host.substring(colon)!=":8443")return false;
  IPAddress ip;if(!ip.fromString(host.substring(0,colon).c_str()))return false;
  return ip[0]==10||(ip[0]==192&&ip[1]==168)||(ip[0]==172&&ip[1]>=16&&ip[1]<=31);
}
bool validToken(const String& s){
  if(s.length()!=64)return false;
  for(unsigned i=0;i<s.length();i++)if(!isDigit(s[i])&&!(s[i]>='a'&&s[i]<='f'))return false;
  return true;
}
bool saveProfiles(){
  JsonDocument d;JsonArray a=d.to<JsonArray>();
  for(unsigned i=0;i<nnet;i++){JsonObject o=a.add<JsonObject>();
    o["s"]=nets[i].ssid;o["p"]=nets[i].pass;o["u"]=nets[i].url;o["t"]=nets[i].token;o["c"]=nets[i].cert;}
  String raw;serializeJson(d,raw);
  return raw.length()<=8500 && prefs.putBytes("profiles",raw.c_str(),raw.length())==raw.length();
}
void loadProfiles(){
  JsonDocument d;
  size_t len=prefs.getBytesLength("profiles");
  if(len==0||len>8500)return;
  auto* raw=(char*)malloc(len); if(!raw)return;
  size_t got=prefs.getBytes("profiles",raw,len);
  bool invalid=got!=len||bool(deserializeJson(d,raw,len));
  free(raw);if(invalid)return;
  for(JsonObject a:d.as<JsonArray>()){
    if(nnet>=MAX_NETS)break;
    nets[nnet++]={String(a["s"]|""),String(a["p"]|""),String(a["u"]|""),String(a["t"]|""),String(a["c"]|"")};
  }
}
void portal(){
  if(!ap){web.send(404,"text/plain","Not available");return;}
  String out=F("<!doctype html><meta charset=utf-8><meta name=viewport content='width=device-width,initial-scale=1'><title>TesterTool</title><style>body{background:#121820;color:#eee;font:18px system-ui;max-width:38em;margin:1.2em auto;padding:0 12px}input,textarea,button{box-sizing:border-box;font:inherit;width:100%;margin:5px 0;padding:8px}article{border:1px solid #49586c;padding:8px;margin:6px 0}small{color:#abc}</style><h2>TesterTool</h2><p>Профили Wi-Fi, сверху приоритетнее. Скрытый SSID можно вписать вручную. До шести профилей. Для RSSI без управления достаточно Wi-Fi.</p>");
  for(unsigned i=0;i<nnet;i++){
    out+="<article>"+h(nets[i].ssid)+"<br><small>"+h(nets[i].url)+"</small><form method=post action=/delete><button name=i value="+String(i)+">Удалить</button></form></article>";
  }
  out+=F(R"PORTAL(<form id=profile method=post action=/add><label>Имя сети Wi-Fi<input name=s maxlength=32 required placeholder='SSID'></label><label>Пароль сети Wi-Fi<input name=p type=password maxlength=63></label><p><small>Для управления роутером заполните следующие три поля. Для измерения сигнала их можно оставить пустыми.</small></p><label>HTTPS-адрес API<input name=u maxlength=160 placeholder='https://192.168.2.1:8443/cgi-bin/testertool'></label><label>Ключ API<input name=t type=password maxlength=128 placeholder='64 символа токена'></label><label>Сертификат PEM<textarea name=c rows=5 maxlength=2600 placeholder='Весь блок BEGIN … END CERTIFICATE'></textarea></label><input type=hidden name=e><p id=err role=alert style='color:#ffb5ab' hidden></p><button id=save>Сохранить профиль</button></form><form method=post action=/done><button>Готово и подключиться</button></form><p><small>Чтобы заменить сохранённый SSID, сохраните его снова. Пароли на странице не показываются.</small></p><script>
const form=document.getElementById('profile'),err=document.getElementById('err'),button=document.getElementById('save');
form.addEventListener('submit',async ev=>{
  ev.preventDefault(); err.hidden=true; button.disabled=true;
  const data=new URLSearchParams(new FormData(form));
  data.set('e',String(Math.floor(Date.now()/1000))); data.set('f','1');
  try {
    const res=await fetch('/add',{method:'POST',body:data});
    if(res.status===204){location.replace('/');return;}
    err.textContent=(await res.text())||'Не удалось сохранить профиль.';
  } catch(e) {err.textContent='Нет связи с ESP32. Проверьте подключение к TesterTool-Setup и повторите попытку.';}
  button.disabled=false;err.hidden=false;
});
</script>)PORTAL");
  web.sendHeader("Cache-Control","no-store");web.send(200,"text/html; charset=utf-8",out);
}
void redirectPortal(){web.sendHeader("Location","/");web.send(303,"text/plain","");}
bool closePortal=false;
void startAP(){
  if(ap)return;
  ++generation; batch=diagIndex=-1;nextNet=0;net=-1;ready=false;
  pendingLog=shownLog="";logLoading=wantNodes=wantBatch=wantStatus=false;
  char pw[16];snprintf(pw,sizeof(pw),"C%08lX",(unsigned long)esp_random());apPass=pw;
  WiFi.disconnect(false,false);WiFi.mode(WIFI_AP);
  if(!WiFi.softAP("TesterTool-Setup",apPass.c_str(),1,0,1)){WiFi.mode(WIFI_STA);banner="Ошибка точки Wi-Fi";repaint=true;return;}
  ap=true;apUntil=millis()+300000;web.begin();page=HOME;repaint=true;
}
void endAP(){
  web.stop();WiFi.softAPdisconnect(true);WiFi.mode(WIFI_STA);
  ap=false;closePortal=false;net=-1;nextNet=0;attemptAt=millis()-12000;page=HOME;repaint=true;
}
void setClock(uint32_t sec){
  if(sec<1700000000||sec>2140000000)return;
  struct timeval tv={time_t(sec),0};settimeofday(&tv,nullptr);
}
void beginWiFi(){
  WiFi.persistent(false);WiFi.mode(WIFI_STA);WiFi.setAutoReconnect(false);
  configTzTime("MSK-3","pool.ntp.org","time.cloudflare.com");
  attemptAt=millis()-12000;
  if(!nnet)startAP();
}
void maintainWifi(uint32_t now){
  if(ap){
    web.handleClient();
    if(closePortal||int32_t(now-apUntil)>=0)endAP();
    return;
  }
  bool online=WiFi.status()==WL_CONNECTED;
  if(online!=wasWifi){
    wasWifi=online;repaint=true;
    if(online){
      note("Wi-Fi подключён");rssi=WiFi.RSSI();
      lastStatus=now-30000;
    }else{
      note("Wi-Fi потерян");++generation;ready=health=false;
      batch=diagIndex=-1;nnodes=0;active="";
      pendingLog=shownLog="";logLoading=wantNodes=wantBatch=wantStatus=false;
      if(page!=LOCAL_LOG)page=HOME;cursor=0;
    }
  }
  if(!online){
    if(nnet&&now-attemptAt>=12000){
      attemptAt=now;WiFi.disconnect(false,false);
      net=nextNet;nextNet=(nextNet+1)%nnet;
      WiFi.begin(nets[net].ssid.c_str(),nets[net].pass.c_str());
    }
  }else if(now-lastSample>=500){
    lastSample=now;int sample=WiFi.RSSI();
    if(sample<0)rssi=(3*rssi+sample)/4;
    if(page==SIGNAL)repaint=true;
  }
}
void webSetup(){
  web.on("/",HTTP_GET,portal);
  web.on("/add",HTTP_POST,[]{
    if(!ap||web.hasHeader("Origin")&&web.header("Origin")!="http://192.168.4.1"){web.send(403,"text/plain","");return;}
    Profile p{web.arg("s"),web.arg("p"),web.arg("u"),web.arg("t"),web.arg("c")};
    p.cert.replace("\r","");p.cert.trim();p.url.trim();p.token.trim();
    const char* invalid=nullptr;
    if(p.ssid.isEmpty()||p.ssid.length()>32)invalid="SSID: введите имя Wi-Fi длиной от 1 до 32 байт.";
    else if(p.pass.length()>63||(!p.pass.isEmpty()&&p.pass.length()<8))invalid="Пароль Wi-Fi: от 8 до 63 символов. Для открытой сети оставьте поле пустым.";
    else if(p.url.isEmpty()&&(!p.token.isEmpty()||!p.cert.isEmpty()))invalid="HTTPS-адрес API: введите адрес. Серый текст в поле не сохраняется.";
    else if(!p.url.isEmpty()){
      if(!validUrl(p.url))invalid="HTTPS-адрес API: нужен локальный IP и адрес вида https://192.168.2.1:8443/cgi-bin/testertool без ?op=status.";
      else if(!validToken(p.token))invalid="Ключ API: вставьте только токен из 64 символов (0–9 и a–f).";
      else if(p.cert.length()>2450||!p.cert.startsWith("-----BEGIN CERTIFICATE-----\n")||!p.cert.endsWith("\n-----END CERTIFICATE-----"))
        invalid="Сертификат PEM: вставьте весь блок BEGIN … END CERTIFICATE вместе с переносами строк.";
    }
    if(invalid){web.send(400,"text/plain; charset=utf-8",invalid);return;}
    if(p.url.isEmpty()){p.token="";p.cert="";}else p.cert+="\n";
    unsigned i=0;while(i<nnet&&nets[i].ssid!=p.ssid)i++;
    if(i==MAX_NETS){web.send(400,"text/plain; charset=utf-8","Максимум 6 профилей. Удалите ненужный профиль или обновите существующий.");return;}
    const unsigned before=nnet;Profile old=nets[i];
    if(i==nnet)++nnet;
    nets[i]=p;
    if(!saveProfiles()){nnet=before;nets[i]=old;web.send(500,"text/plain; charset=utf-8","Не удалось записать профиль во флеш-память ESP32.");return;}
    uint32_t sec=strtoul(web.arg("e").c_str(),nullptr,10);
    if(sec>1700000000&&sec<2140000000){setClock(sec);prefs.putULong("epoch",sec);}
    if(web.arg("f")=="1")web.send(204,"text/plain","");
    else redirectPortal();
  });
  web.on("/delete",HTTP_POST,[]{
    if(!ap||web.hasHeader("Origin")&&web.header("Origin")!="http://192.168.4.1"){web.send(403,"text/plain","");return;}
    String a=web.arg("i");
    if(a.length()!=1||a[0]<'0'||unsigned(a[0]-'0')>=nnet){web.send(400,"text/plain","Bad profile");return;}
    unsigned i0=a[0]-'0';Profile old=nets[i0];
    for(unsigned i=i0;i+1<nnet;i++)nets[i]=nets[i+1];
    nets[--nnet]=Profile{};
    if(!saveProfiles()){
      for(unsigned i=nnet;i>i0;i--)nets[i]=nets[i-1];
      ++nnet;nets[i0]=old;web.send(500,"text/plain","Flash write failed");return;
    }
    redirectPortal();
  });
  web.on("/done",HTTP_POST,[]{
    if(!ap||web.hasHeader("Origin")&&web.header("Origin")!="http://192.168.4.1"){web.send(403,"text/plain","");return;}
    web.send(200,"text/plain; charset=utf-8","Настройки сохранены. Можно вернуться в свою сеть.");closePortal=true;
  });
  const char* headers[]={"Origin"};web.collectHeaders(headers,1);
}
void freshPage(Panel p,int focus=0){
  if(p!=REMOTE_LOG){pendingLog=shownLog="";logLoading=false;}
  if(p!=SERVERS){wantNodes=wantBatch=false;}
  if(p!=CONTROL)wantStatus=false;
  page=p;cursor=focus;encoderRemainder=0;repaint=true;
}
void setState(JsonDocument& d){
  bool a=d["podkop"]|false, s=d["box"]|false, e=d["enabled"]|false;
  if(ready&&a!=podkop)note(a?"Подкоп запущен":"Подкоп остановлен");
  if(ready&&s!=box)note(s?"sing-box запущен":"sing-box остановлен");
  if(ready&&e!=autostart)note(e?"Автозапуск включён":"Автозапуск выключен");
  podkop=a;box=s;autostart=e;ready=true;
}
void stepDone(bool success,const String& why){
  if(diagIndex<0||diagIndex>4)return;
  checks[diagIndex]=success?CheckResult::Passed:CheckResult::Failed;
  reasons[diagIndex]=why;repaint=true;
  if(!success){note(String("Диагностика: ")+labels[diagIndex]);diagIndex=-1;return;}
  if(++diagIndex==5){diagIndex=-1;note("Диагностика: OK");}
}
void startDiag(){
  for(int i=0;i<5;i++){checks[i]=CheckResult::Pending;reasons[i]="";}
  freshPage(TEST);diagIndex=0;
}
void parseNodes(JsonDocument& d){
  Node prior[MAX_NODES]; unsigned count=nnodes;
  for(unsigned i=0;i<count;i++)prior[i]=nodes[i];
  nnodes=0;
  String s=d["active"]|"";
  if(!active.isEmpty()&&s!=active)note("Сервер: "+s);
  active=s;
  for(JsonObject a:d["nodes"].as<JsonArray>()){
    if(nnodes==MAX_NODES)break;
    Node& n=nodes[nnodes++];n.name=String(a["name"]|"");n.ms=-2;n.measuredAt=0;
    for(unsigned i=0;i<count;i++)if(prior[i].name==n.name){n.ms=prior[i].ms;n.measuredAt=prior[i].measuredAt;break;}
  }
}
String apiFailure(int code,JsonDocument& d,bool invalidJson){
  if(code==401)return "Проверьте ключ";
  if(code<=0)return "Нет связи с API";
  if(invalidJson)return "Некорректный ответ";
  const String error=d["error"]|"";
  if(error=="clash_unavailable")return "Нет API sing-box";
  if(error=="clash_config_invalid")return "Настройте API sing-box";
  if(error=="clash_group_unavailable")return "Нет группы URL-теста";
  if(error=="clash_group_ambiguous")return "Несколько групп";
  if(error=="clash_response_invalid")return "Ошибка API sing-box";
  if(error=="source_denied")return "Выберите сеть пульта";
  if(error=="no_active_node")return "Нет активного сервера";
  if(error=="active_changed")return "Сервер сменился";
  if(error=="unknown_node")return "Сервер исчез из списка";
  if(error=="unknown_operation")return "Обновите API роутера";
  return code==200?String("Ошибка ответа API"):String("Ошибка HTTP ")+String(code);
}
void startBatch(){
  if(!nnodes){banner="Нет серверов";return;}
  for(unsigned i=0;i<nnodes;i++){nodes[i].ms=-2;nodes[i].measuredAt=0;}
  banner="";batch=0;
}
void acceptReply(){
  if(xQueueReceive(replyQ,&incoming,0)!=pdTRUE)return;
  busy=false;
  if(incoming.gen!=generation)return;
  JsonDocument d;
  auto err=deserializeJson(d,incoming.body);
  bool ok=incoming.code==200&&!err&&(d["ok"]|false);
  String op=incoming.op;
  String why=ok?String():apiFailure(incoming.code,d,bool(err));
  if(op=="op=status"){
    wantStatus=false;
    if(page==CONTROL)banner=why;
    if(ok){
      setState(d);
      if(!health)note("API роутера доступен");
      health=true;
    }else{
      if(health)note("Связь с API потеряна");
      health=ready=false;
    }
    if(diagIndex==0)stepDone(ok,ok?"Доступен":why);
  }else if(op=="op=wan"){
    if(page==TEST&&diagIndex==1){
      bool up=ok&&(d["up"]|false);
      stepDone(up,up?"Доступен":ok?"Нет ответа WAN":why);
    }
  }else if(op=="op=active"){
    if(page==TEST&&diagIndex==4){
      int ms=d["ms"]|-1;
      if(ok&&ms>0)stepDone(true,String(d["name"]|"")+" "+String(ms)+" мс");
      else stepDone(false,ok?"Сервер не ответил":why);
    }
  }else if(op=="op=nodes"){
    if(ok&&batch<0)parseNodes(d);
    if(page==SERVERS){
      wantNodes=false;
      if(ok){banner="";if(wantBatch&&batch<0)startBatch();}
      else banner=why;
      wantBatch=false;
    }
  }else if(op.startsWith("op=delay")){
    if(batch<0||batch>=int(nnodes))return;
    if(!ok){
      batch=-1;
      if(page==SERVERS)banner=why;
      note("Проверка: "+why);
    }else{
      nodes[batch].ms=d["ms"]|-1;nodes[batch].measuredAt=millis();
      if(++batch>=int(nnodes)){
        batch=-1;note("Проверка серверов завершена");
        if(page==SERVERS)wantNodes=true;
      }
    }
  }else if(op=="op=routerlog"||op=="op=proxylog"){
    if(page==REMOTE_LOG&&shownLog==op&&pendingLog.isEmpty()){
      logLoading=false;
      nlines=0;if(ok)for(JsonVariant a:d["lines"].as<JsonArray>()){if(nlines>=16)break;routerLines[nlines++]=String(a.as<const char*>());}
      else banner=why;
    }
  }else if(op=="op=stop"||op=="op=enable"||op=="op=disable"||op=="op=restart"||op=="op=start"){
    String result=why;
    if(ok){
      setState(d);
      bool expected=(op=="op=stop"&&!podkop&&!box)||(op=="op=enable"&&autostart)||
                    (op=="op=disable"&&!autostart)||
                    ((op=="op=restart"||op=="op=start")&&podkop&&box);
      result=expected?"Команда выполнена":"Нет подтверждения";
    }
    if(page==CONTROL)banner=result;
    note(result);
  }
  repaint=true;
}
void background(uint32_t now){
  acceptReply();
  if(ap||busy||!wasWifi)return;
  if(diagIndex==0){if(!request("op=status"))stepDone(false,"Нет профиля API");return;}
  if(diagIndex==1){if(!request("op=wan"))stepDone(false,"Нет профиля API");return;}
  if(diagIndex==2){stepDone(podkop,podkop?"Запущен":"Не запущен");return;}
  if(diagIndex==3){stepDone(box,box?"Запущен":"Не запущен");return;}
  if(diagIndex==4){if(!request("op=active"))stepDone(false,"Нет профиля API");return;}
  if(page==REMOTE_LOG&&!pendingLog.isEmpty()){
    if(!request(pendingLog)){logLoading=false;banner="Нет профиля API";}
    pendingLog="";repaint=true;return;
  }
  if(page==SERVERS&&wantNodes&&batch<0){
    wantNodes=false;
    if(!request("op=nodes")){wantBatch=false;banner="Нет профиля API";repaint=true;}
    return;
  }
  if(page==CONTROL&&wantStatus){
    wantStatus=false;
    if(!request("op=status")){banner="Нет профиля API";repaint=true;}
    return;
  }
  if(batch>=0){if(!request("op=delay&id="+nodes[batch].name))batch=-1;return;}
  
  if(now-lastStatus>25000){lastStatus=now;if(request("op=status"))return;}
  if(page==HOME&&ready&&box&&now-lastNodes>40000){lastNodes=now;request("op=nodes");}
}

constexpr uint16_t MUTED_TEXT=0x9D77;
constexpr uint16_t SELECTED_BG=0x122B, PANEL_BG=0x10E5;
constexpr uint16_t UI_BLUE=0x66BF, UI_GREEN=0x6734, UI_AMBER=0xFE0E, UI_RED=0xFC0F, UI_ERROR_BG=0x3105;
uint8_t glyphIndex(const unsigned char*& p){
  uint16_t u=*p++;
  if(u>=0xC0&&u<0xE0&&(*p&0xC0)==0x80){uint16_t tail=*p++;u=((u&31)<<6)|(tail&63);}
  else if(u>=0x80){while((*p&0xC0)==0x80)++p;u='?';}
  return u>=32&&u<=126?u-32:u>=0x410&&u<=0x44F?95+u-0x410:u==0x401?159:u==0x451?160:'?'-32;
}
int glyphCount(const String& s){
  const auto* cur=reinterpret_cast<const unsigned char*>(s.c_str());
  int count=0;
  while(*cur){glyphIndex(cur);++count;}
  return count;
}
void drawGlyph(int x,int y,uint8_t idx,uint16_t color,int scale,bool smooth=false){
  for(int row=0;row<UI_FONT_HEIGHT;row++){
    const int y0=y+row*scale;
    if(!screen.intersectsBand(y0,scale))continue;
    uint16_t levels=pgm_read_word(&testerToolFont[idx][row]);
    for(int col=0;levels;col++,levels>>=2){
      const unsigned alpha=levels&3;
      if(smooth){
        if(alpha)screen.blendRect(x+col*scale,y0,scale,color,alpha);
      }else if(alpha>=2)screen.fillRect(x+col*scale,y0,scale,scale,color);
    }
  }
}
void txt(int x,int y,const String& s,uint16_t color=ST77XX_WHITE,int scale=1,int maxw=150,bool smooth=false){
  const auto* p=reinterpret_cast<const unsigned char*>(s.c_str());
  int room=min(maxw,int(screen.width())-x);
  int total=0;
  for(auto q=p;*q&&total<=room;){glyphIndex(q);total+=UI_FONT_ADVANCE*scale;}
  const int dots=3*UI_FONT_ADVANCE*scale;
  const bool clipped=total>room;
  if(clipped)room-=dots;
  while(*p){
    const auto idx=glyphIndex(p); const int w=UI_FONT_ADVANCE*scale;
    if(w>room)break;
    drawGlyph(x,y,idx,color,scale,smooth);x+=w;room-=w;
  }
  if(clipped&&room>=0)
    for(int j=0;j<3;j++){drawGlyph(x,y,'.'-32,color,scale,smooth);x+=UI_FONT_ADVANCE*scale;}
}
void drawSetup(){
  txt(8,4,"Настройка Wi-Fi",ST77XX_CYAN);
  txt(8,22,"TesterTool-Setup");
  txt(8,39,"Пароль:",MUTED_TEXT);
  screen.drawRoundRect(7,54,146,34,4,ST77XX_CYAN);
  // Built-in ASCII font, nine fixed-width characters (108 px at 2x).
  screen.setFont(nullptr);
  screen.setTextWrap(false);
  screen.setTextSize(2,3);
  screen.setTextColor(ST77XX_WHITE);
  screen.setCursor((screen.width()-12*int(apPass.length()))/2,59);
  screen.print(apPass);
  txt(8,93,"Браузер: "+WiFi.softAPIP().toString());
  txt(8,111,"Назад: закрыть",MUTED_TEXT);
}
const char* title(){
  switch(page){
    case MENU:return "Меню";case DIAG:case TEST:return "Диагностика";
    case CONTROL:case CONFIRM:return "Podkop";case SERVERS:return "Серверы";
    case SIGNAL:return "Сигнал Wi-Fi";case LOCAL_LOG:return "События";
    case REMOTE_LOG:return shownLog=="op=proxylog"?"Журнал Подкопа":"Журнал роутера";
    case LOG_MENU:return "Журнал";default:return "";
  }
}
void uiCenter(int y,const String& s,uint16_t color=ST77XX_WHITE,int scale=1,bool smooth=false){
  const int w=glyphCount(s)*UI_FONT_ADVANCE*scale;
  txt(max(8,(160-w)/2),y,s,color,scale,144,smooth);
}
void uiRight(int y,const String& s,uint16_t color=MUTED_TEXT,int edge=151){
  txt(max(7,edge-glyphCount(s)*UI_FONT_ADVANCE),y,s,color);
}
void uiFooter(const String& left,const String& right=String()){
  screen.drawFastHLine(7,106,146,BORDER);
  txt(7,111,left,MUTED_TEXT,1,right.isEmpty()?146: max(42,138-UI_FONT_ADVANCE*glyphCount(right)));
  if(!right.isEmpty())uiRight(111,right);
}
void row(int y,bool selected,String text,uint16_t color=GRAY,uint16_t ink=MUTED_TEXT){
  if(selected)screen.fillRoundRect(7,y,146,16,3,SELECTED_BG);
  if(color!=GRAY||selected)screen.fillRect(7,y+3,2,10,color!=GRAY?color:UI_BLUE);
  txt(14,y+1,text,selected&&ink==MUTED_TEXT?ST77XX_WHITE:ink,1,136);
}
unsigned countItems(){
  switch(page){
    case HOME:return 1;case MENU:return 5;case DIAG:return 1;case TEST:return 5;
    case CONTROL:return 3;case LOG_MENU:return 3;case SERVERS:return nnodes+1;
    case LOCAL_LOG:return max(1u,nnotes);case REMOTE_LOG:return max(1u,nlines);
    case CONFIRM:return 2;default:return 1;
  }
}
void uiDelay(unsigned frameTime,const Node* n,String& label,uint16_t& color){
  const int ms=!n||frameTime-n->measuredAt>180000?-2:n->ms;
  label=ms>=0?String(ms)+" мс":ms==-1?"Нет":"--";
  color=ms>=0?UI_GREEN:ms==-1?UI_RED:MUTED_TEXT;
}
void renderFrame(uint32_t frameTime){
  if(page==HOME){
    if(ap){drawSetup();}
    else if(!wasWifi){
      uiCenter(28,"Подключение к сети");uiCenter(70,"Назад 3 сек:",MUTED_TEXT);
      uiCenter(86,"настройка Wi-Fi",MUTED_TEXT);
    }else{
      uiCenter(16,"OpenWrt",UI_BLUE,2,true);uiCenter(47,"tester",ST77XX_WHITE,1,true);
      screen.fillRoundRect(10,76,140,31,4,PANEL_BG);
      screen.drawRoundRect(10,76,140,31,4,BORDER);
      screen.fillRect(20,90,4,4,UI_GREEN);
      txt(30,83,WiFi.SSID(),ST77XX_WHITE,1,112);
    }
    return;
  }
  txt(7,4,title());screen.drawFastHLine(7,21,146,BORDER);
  if(page==SIGNAL){
    const uint16_t c=rssi>=-60?UI_GREEN:rssi>=-74?UI_AMBER:UI_RED;
    const unsigned bars=rssi>=-50?4:rssi>=-60?3:rssi>=-74?2:1;
    screen.fillRoundRect(12,28,136,54,5,PANEL_BG);
    screen.drawRoundRect(12,28,136,54,5,c);
    uiCenter(32,String(rssi)+" dBm",c,2);
    uiCenter(60,rssi>=-60?"Хороший сигнал":rssi>=-74?"Средний сигнал":"Слабый сигнал");
    for(unsigned i=0;i<4;i++)screen.fillRoundRect(42+i*20,91,16,4,1,i<bars?c:BORDER);
    uiFooter("Назад","2.4 ГГц");return;
  }
  if(page==TEST){
    for(int i=0;i<5;i++){
      const int y=23+i*16;
      const bool passed=checks[i]==CheckResult::Passed, failed=checks[i]==CheckResult::Failed;
      const uint16_t color=passed?UI_GREEN:failed?UI_RED:GRAY;
      const char* status=passed?"OK":failed?"Сбой":diagIndex==i?"...":"--";
      if(i==cursor)screen.fillRoundRect(7,y,146,16,3,failed?UI_ERROR_BG:SELECTED_BG);
      else if(failed)screen.fillRoundRect(7,y,146,16,3,UI_ERROR_BG);
      screen.fillRect(10,y+5,3,6,color);
      txt(18,y+1,labels[i],passed||failed||diagIndex==i?ST77XX_WHITE:MUTED_TEXT,1,
          125-UI_FONT_ADVANCE*glyphCount(status));
      uiRight(y+1,status,color,148);
    }
    const String why=reasons[cursor];
    if(!why.isEmpty())uiFooter(why);
    else uiFooter("Назад",diagIndex>=0?"Проверка...":"");
    return;
  }
  int top=23, visible=5;
  if(page==SERVERS){
    screen.fillRoundRect(7,25,146,23,4,PANEL_BG);
    screen.drawRoundRect(7,25,146,23,4,BORDER);
    const Node* current=nullptr;
    for(unsigned i=0;i<nnodes;i++)if(nodes[i].name==active){current=&nodes[i];break;}
    String delay;uint16_t color;uiDelay(frameTime,current,delay,color);
    if(active.isEmpty())txt(13,29,"Нет активного",MUTED_TEXT);
    else{txt(13,29,active,UI_AMBER,1,126-UI_FONT_ADVANCE*glyphCount(delay));uiRight(29,delay,color,147);}
    top=52;visible=3;
  }
  if(page==CONTROL){
    top=41;visible=3;
    const uint16_t c=ready?(podkop?UI_GREEN:UI_RED):MUTED_TEXT;
    screen.fillRect(9,29,4,4,c);txt(19,24,ready?(podkop?"Работает":"Остановлен"):"Статус неизвестен",c);
    // Keep the separate sing-box status visible if it disagrees with Podkop.
    if(ready&&podkop!=box)txt(14,91,box?"sing-box запущен":"sing-box остановлен",MUTED_TEXT);
  }
  bool emptyLog=(page==LOCAL_LOG&&!nnotes)||(page==REMOTE_LOG&&!nlines);
  const int count=int(countItems());
  const int start=max(0,cursor-visible+1);
  if(emptyLog){
    screen.fillRoundRect(7,40,146,34,4,PANEL_BG);
    const char* empty=page==REMOTE_LOG&&logLoading?"Загрузка...":banner.isEmpty()?"Нет записей":"Нет данных";
    uiCenter(50,empty);
  }else{
    if(count>visible){
      const int height=visible*16-1;
      const int thumb=max(5,height*visible/count);
      const int y=top+(height-thumb)*start/(count-visible);
      screen.drawFastVLine(157,top,height,BORDER);screen.drawFastVLine(157,y,thumb,MUTED_TEXT);
    }
    for(int i=start;i<count&&i<start+visible;i++){
      String label;uint16_t color=GRAY, ink=MUTED_TEXT;
      const int y=top+(i-start)*(page==CONTROL?18:16);
      switch(page){
        case MENU: {const char* a[]={"Диагностика","Управление Podkop","Серверы","Сигнал Wi-Fi","Журнал"};label=a[i];break;}
        case DIAG:label="Начать проверку";break;
        case CONTROL:
          if(i==0)label="Перезапустить";
          if(i==1){label=ready?(podkop?"Остановить":"Запустить"):"Статус неизвестен";ink=ready?(podkop?UI_RED:UI_GREEN):MUTED_TEXT;}
          if(i==2)label=ready?(autostart?"Автозапуск: вкл":"Автозапуск: выкл"):"Автозапуск: ?";
          break;
        case CONFIRM:label=i==0?"Отмена":"Подтвердить";ink=i==1?UI_AMBER:MUTED_TEXT;break;
        case SERVERS:
          if(unsigned(i)==nnodes){label=batch<0?"Проверить все":"Проверка...";break;}
          {
            const Node& n=nodes[i];const bool current=n.name==active;
            String delay;uiDelay(frameTime,&n,delay,color);
            if(i==cursor)screen.fillRoundRect(7,y,146,16,3,SELECTED_BG);
            screen.fillRect(10,y+5,3,5,current?UI_AMBER:color);
            txt(19,y+1,n.name,current?UI_AMBER:ST77XX_WHITE,1,123-UI_FONT_ADVANCE*glyphCount(delay));
            uiRight(y+1,delay,color,147);continue;
          }
        case LOG_MENU:{const char* l[]={"События","Журнал Подкопа","Журнал роутера"};label=l[i];break;}
        case LOCAL_LOG:label=notices[i];ink=ST77XX_WHITE;break;
        case REMOTE_LOG:label=routerLines[nlines-1-i];ink=ST77XX_WHITE;break;
        default: break;
      }
      row(y,i==cursor,label,color,ink);
    }
  }
  if(!banner.isEmpty()){uiFooter(banner);return;}
  if(page==SERVERS){
    if(wantNodes||wantBatch)uiFooter("Загрузка...");
    else uiFooter("Назад",start+visible<count?"Вниз ещё":"");
    return;
  }
  if(page==CONTROL&&(wantStatus||(!ready&&busy))){uiFooter("Загрузка...");return;}
  const char* action=page==MENU||page==LOG_MENU?"Открыть":
                     page==CONTROL||page==CONFIRM?"Выбрать":page==DIAG?"Начать":"";
  uiFooter("Назад",action);
}
void draw(){
  repaint=false;
  const uint32_t frameTime=millis();
  for(int y=0;y<DisplayBand::H;y+=DisplayBand::ROWS){
    screen.beginBand(y);
    renderFrame(frameTime);
    screen.present();
  }
}
void selectItem(){
  switch(page){
    case MENU:
      menuCursor=cursor;banner="";
      if(cursor==0)freshPage(DIAG);
      else if(cursor==1){freshPage(CONTROL);wantStatus=true;}
      else if(cursor==2){freshPage(SERVERS);wantNodes=batch<0;}
      else if(cursor==3)freshPage(SIGNAL);
      else freshPage(LOG_MENU);
      break;
    case DIAG:startDiag();break;
    case CONTROL:
      if(busy||!ready){banner="Сначала нужен статус";break;}
      pendingCommand=cursor==0?"restart":cursor==1?(podkop?"stop":"start"):(autostart?"disable":"enable");
      if(pendingCommand=="start"){if(request("op=start",true))note("Запрошен запуск");}
      else{controlCursor=cursor;freshPage(CONFIRM);}
      break;
    case CONFIRM:
      if(cursor==1){
        if(!request("op="+pendingCommand,true)){banner="Команда не отправлена";break;}
        note("Команда: "+pendingCommand);
      }
      freshPage(CONTROL,controlCursor);break;
    case SERVERS:
      if(cursor==int(nnodes)&&batch<0){
        banner="";
        wantBatch=true;
        wantNodes=true;
      }
      break;
    case LOG_MENU:
      journalCursor=cursor;
      if(cursor==0)freshPage(LOCAL_LOG);
      else {
        const String op=cursor==1?"op=proxylog":"op=routerlog";
        nlines=0;banner="";freshPage(REMOTE_LOG);
        shownLog=op;
        pendingLog=shownLog;logLoading=true;
      }
      break;
    default:break;
  }
  repaint=true;
}
void backPage(){
  banner="";
  if(ap){endAP();return;}
  if(page==MENU)freshPage(HOME);
  else if(page==TEST){diagIndex=-1;freshPage(DIAG);}
  else if(page==CONFIRM)freshPage(CONTROL,controlCursor);
  else if(page==LOCAL_LOG||page==REMOTE_LOG)freshPage(LOG_MENU,journalCursor);
  else if(page!=HOME)freshPage(MENU,menuCursor);
}
void moveCursor(int step){
  if(!step||ap||!wasWifi)return;
  if(page==HOME){
    // Fresh entry from HOME is distinct from returning from a submenu.
    if(step>0)freshPage(MENU,0);
  }else if(page!=SIGNAL){
    const int next=max(0,min(cursor+step,int(countItems())-1));
    if(next!=cursor){cursor=next;repaint=true;}
  }
}
void setup(){
  pinMode(A,INPUT_PULLUP);pinMode(B,INPUT_PULLUP);
  enter.begin();back.begin();prevAB=(digitalRead(A)<<1)|digitalRead(B);
  attachInterrupt(digitalPinToInterrupt(A),rotateInput,CHANGE);
  attachInterrupt(digitalPinToInterrupt(B),rotateInput,CHANGE);
  SPI.begin(CLK,-1,MOSI_PIN,CS);
  tft.initR(INITR_BLACKTAB);
  // Keep the larger RGB565 burst writes within a conservative TFT clock rate.
  tft.setSPISpeed(8000000);
  tft.setRotation(1);
  prefs.begin("testertool",false);
  setClock(prefs.getULong("epoch",0));
  loadProfiles();webSetup();
  inputQ=xQueueCreate(1,sizeof(Job));replyQ=xQueueCreate(1,sizeof(Answer));
  if(!inputQ||!replyQ||xTaskCreate(networkWorker,"testerToolTLS",12288,nullptr,1,nullptr)!=pdPASS){
    for(int y=0;y<DisplayBand::H;y+=DisplayBand::ROWS){
      screen.beginBand(y);txt(8,15,"Не хватает памяти",ST77XX_RED);screen.present();
    }
    for(;;)delay(1000);
  }
  beginWiFi();
}
void loop(){
  uint32_t now=millis();maintainWifi(now);background(now);
  int backEvent=back.poll(now,true), enterEvent=enter.poll(now,false);
  if(backEvent==2)startAP();
  else if(backEvent==1)backPage();
  else if(enterEvent==1&&!ap&&page!=HOME&&wasWifi)selectItem();
  int32_t raw;
  portENTER_CRITICAL(&mux);raw=turns;turns=0;portEXIT_CRITICAL(&mux);
  encoderRemainder+=raw;int step=encoderRemainder/PER_STEP;encoderRemainder%=PER_STEP;
  moveCursor(step);
  if(cursor>=int(countItems()))cursor=int(countItems())-1;
  if(repaint&&now-lastPaint>=70){lastPaint=now;draw();}
  delay(2);
}




