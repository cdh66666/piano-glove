#pragma once
#include <stddef.h>
#include <stdint.h>

// Shared with native tests. Clock/idle/service and the client stay on the
// calling loop: no task, lock, HTTP recursion or concurrent servo access.
namespace webservertiming {
constexpr size_t maximumHeaderBytes=8192,maximumBodyBytes=16384,maximumRequestBytes=maximumHeaderBytes+maximumBodyBytes+1024;
// Offset just past the blank line, or 0 while the header is incomplete.
inline size_t headerEnd(const char*d,size_t n){for(size_t i=3;i<n;++i)if(d[i]=='\n'&&d[i-1]=='\r'&&d[i-2]=='\n'&&d[i-3]=='\r')return i+1;return 0;}
inline char lower(char c){return c>='A'&&c<='Z'?char(c+32):c;}
// Value of a header (lower-case name) inside [0,end); returns its length.
inline size_t headerValue(const char*d,size_t end,const char*name,const char*&value){
 size_t nameLength=0;while(name[nameLength])++nameLength;
 for(size_t i=0;i+2<end;){
  if(d[i]!='\r'||d[i+1]!='\n'){++i;continue;}
  size_t at=i+2,k=0;while(k<nameLength&&at+k<end&&lower(d[at+k])==name[k])++k;
  if(k==nameLength&&at+k<end&&d[at+k]==':'){at+=k+1;while(at<end&&d[at]==' ')++at;size_t stop=at;while(stop<end&&d[stop]!='\r')++stop;value=d+at;return stop-at;}
  i+=2;
 }
 return 0;
}
inline size_t contentLength(const char*d,size_t end){const char*v=nullptr;size_t n=headerValue(d,end,"content-length",v),out=0;for(size_t i=0;i<n&&v[i]>='0'&&v[i]<='9'&&out<1000000;++i)out=out*10+(v[i]-'0');return out;}
// Oversized headers/bodies count as complete so the parser can reject them.
inline bool requestComplete(const char*d,size_t n){
 if(!n)return false;const size_t end=headerEnd(d,n);
 if(!end)return n>maximumHeaderBytes;
 const size_t body=contentLength(d,end);return body>maximumBodyBytes||n-end>=body;
}
inline bool wantsKeepAlive(const char*d,size_t end){
 if(!end)return false;const char*v=nullptr;const size_t n=headerValue(d,end,"connection",v);
 for(size_t i=0;i+5<=n;++i)if(lower(v[i])=='c'&&lower(v[i+1])=='l'&&lower(v[i+2])=='o'&&lower(v[i+3])=='s'&&lower(v[i+4])=='e')return false;
 return true;
}
inline bool expired(uint32_t now,uint32_t started,uint32_t budget){return uint32_t(now-started)>=budget;}
template<class Client,class Clock,class Idle,class Service>
bool byte(Client&client,uint8_t&out,uint32_t started,uint32_t budget,Clock now,Idle idle,Service service){
 for(;;){service();if(expired(now(),started,budget))return false;if(client.available()){int value=client.read();if(value>=0){out=uint8_t(value);return true;}}if(!client.connected())return false;idle();}
}
template<class Client,class Text,class Clock,class Idle,class Service>
bool line(Client&client,Text&out,size_t maximum,uint32_t started,uint32_t budget,Clock now,Idle idle,Service service){
 out="";uint8_t value;
 while(byte(client,value,started,budget,now,idle,service)){
  if(value=='\r'){if(!byte(client,value,started,budget,now,idle,service))return false;return value=='\n';}
  if(value=='\n'||!value||out.length()>=maximum)return false;
  out+=char(value);
 }return false;
}
template<class Client,class Clock,class Idle,class Service>
bool body(Client&client,char*out,size_t length,size_t&received,uint32_t started,uint32_t budget,Clock now,Idle idle,Service service){
 received=0;uint8_t value;while(received<length){if(!byte(client,value,started,budget,now,idle,service))return false;out[received++]=char(value);}out[received]=0;return true;
}
// tryWrite must perform one nonblocking send. -1 is retryable, -2 fatal.
template<class Writer,class Clock,class Idle,class Service>
size_t write(const char*data,size_t length,uint32_t responseStarted,uint32_t responseBudget,uint32_t idleBudget,Writer tryWrite,Clock now,Idle idle,Service service){
 size_t sent=0;uint32_t progress=now();
 while(sent<length){
  service();uint32_t sampled=now();if(expired(sampled,responseStarted,responseBudget)||expired(sampled,progress,idleBudget))break;
  size_t amount=length-sent;if(amount>1436)amount=1436;int result=tryWrite(data+sent,amount);
  if(result>0){if(size_t(result)>amount)break;sent+=result;progress=now();}
  else if(result==-2)break;else idle();
 }return sent;
}
}
