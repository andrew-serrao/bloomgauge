// Read-only Apple SMC layout and M1-M5 sensor mappings adapted from exelban/Stats.
// See THIRD_PARTY_NOTICES.md. This helper implements no SMC writes.
#import <Foundation/Foundation.h>
#include <IOKit/IOKitLib.h>
#include <IOKit/ps/IOPowerSources.h>
#include <mach/mach.h>
#include <sys/sysctl.h>
#include <unistd.h>
#include <math.h>

typedef struct { uint8_t major,minor,build,reserved; uint16_t release; } SMCVersion;
typedef struct { uint16_t version,length; uint32_t cpu,gpu,mem; } SMCLimit;
typedef struct { uint32_t dataSize,dataType; uint8_t attributes; } SMCInfo;
typedef struct { uint32_t key; SMCVersion vers; SMCLimit limit; SMCInfo info; uint8_t result,status,command; uint32_t data; uint8_t bytes[32]; } SMCData;
_Static_assert(sizeof(SMCData)==80, "SMC ABI must be 80 bytes");
_Static_assert(offsetof(SMCData, bytes)==48, "SMC byte offset must be 48");
static io_connect_t smc;
static uint32_t keycode(const char *k){return (uint32_t)(unsigned char)k[0]<<24|(uint32_t)(unsigned char)k[1]<<16|(uint32_t)(unsigned char)k[2]<<8|(unsigned char)k[3];}
// One SMC key as read: whether it exists, its 4-character data type and the decoded value (NAN
// when the type isn't one decoded here).
typedef struct { BOOL present; uint32_t type; double value; } SMCReading;
typedef SMCReading (*SMCReader)(const char *key);
static double decodeSMC(uint32_t type,const uint8_t *b){
 if(type==keycode("flt ")){float v;memcpy(&v,b,4);return v;}
 if(type==keycode("sp78"))return (int16_t)((b[0]<<8)|b[1])/256.0;
 if(type==keycode("fpe2"))return ((b[0]<<8)|b[1])/4.0;
 if(type==keycode("ui8 "))return b[0];
 if(type==keycode("ui16"))return (b[0]<<8)|b[1];
 if(type==keycode("ui32"))return (double)((uint32_t)b[0]<<24|(uint32_t)b[1]<<16|(uint32_t)b[2]<<8|b[3]);
 return NAN;
}
static SMCReading smcRead(const char *key){
 SMCReading none={NO,0,NAN};
 if(!smc)return none;
 SMCData in={0},out={0};size_t n=sizeof(out);in.key=keycode(key);in.command=9;
 if(IOConnectCallStructMethod(smc,2,&in,sizeof(in),&out,&n)||out.result||out.info.dataSize>32)return none;
 uint32_t type=out.info.dataType;in.info.dataSize=out.info.dataSize;in.command=5;n=sizeof(out);
 if(IOConnectCallStructMethod(smc,2,&in,sizeof(in),&out,&n)||out.result)return none;
 return (SMCReading){YES,type,decodeSMC(type,out.bytes)};
}
static double sensor(const char *key){return smcRead(key).value;}
static double average(const char **keys,int count){double total=0;int found=0;for(int i=0;i<count;i++){double v=sensor(keys[i]);if(isfinite(v)&&v>0&&v<130){total+=v;found++;}}return found?total/found:NAN;}
static id number(double n){return isfinite(n)?@(n):(id)[NSNull null];}
// CPU and GPU temperature keys per chip generation (Stats, Modules/Sensors/values.swift). A key
// from another generation can be a different sensor, so only this chip's set is read. An M5, a
// later chip or an unrecognized name keeps the M5 set. No key found sends null temperatures.
static const char *m1Cpu[]={"Tp09","Tp0T","Tp01","Tp05","Tp0D","Tp0H","Tp0L","Tp0P","Tp0X","Tp0b"},*m1Gpu[]={"Tg05","Tg0D","Tg0L","Tg0T"};
static const char *m2Cpu[]={"Tp1h","Tp1t","Tp1p","Tp1l","Tp01","Tp05","Tp09","Tp0D","Tp0X","Tp0b","Tp0f","Tp0j"},*m2Gpu[]={"Tg0f","Tg0j"};
static const char *m3Cpu[]={"Te05","Te0L","Te0P","Te0S","Tf04","Tf09","Tf0A","Tf0B","Tf0D","Tf0E","Tf44","Tf49","Tf4A","Tf4B","Tf4D","Tf4E"},*m3Gpu[]={"Tf14","Tf18","Tf19","Tf1A","Tf24","Tf28","Tf29","Tf2A"};
static const char *m4Cpu[]={"Te05","Te0S","Te09","Te0H","Tp01","Tp05","Tp09","Tp0D","Tp0V","Tp0Y","Tp0b","Tp0e"};
static const char *m4Gpu[]={"Tg0G","Tg0H","Tg0K","Tg0L","Tg0d","Tg0e","Tg0j","Tg0k"},*m4ProGpu[]={"Tg1U","Tg1k","Tg0K","Tg0L","Tg0d","Tg0e","Tg0j","Tg0k"};
static const char *m5Cpu[]={"Tp00","Tp04","Tp08","Tp0C","Tp0G","Tp0K","Tp0O","Tp0R","Tp0U","Tp0X","Tp0a","Tp0d","Tp0g","Tp0j","Tp0m","Tp0p","Tp0u","Tp0y"};
static const char *m5Gpu[]={"Tg0U","Tg0X","Tg0d","Tg0g","Tg0j","Tg1Y","Tg1c","Tg1g"};
#define KEYS(a) a,(int)(sizeof(a)/sizeof(*(a)))
typedef struct { const char **keys; int count; } Keys;
static int generation(const char *chip){return !strncmp(chip,"Apple M",7)&&isdigit((unsigned char)chip[7])?atoi(chip+7):0;}
static void temperatureKeys(const char *chip,Keys *cpu,Keys *gpu){
 BOOL larger=strstr(chip," Pro")||strstr(chip," Max")||strstr(chip," Ultra");
 switch(generation(chip)){
  case 1:*cpu=(Keys){KEYS(m1Cpu)};*gpu=(Keys){KEYS(m1Gpu)};break;
  case 2:*cpu=(Keys){KEYS(m2Cpu)};*gpu=(Keys){KEYS(m2Gpu)};break;
  case 3:*cpu=(Keys){KEYS(m3Cpu)};*gpu=(Keys){KEYS(m3Gpu)};break;
  case 4:*cpu=(Keys){KEYS(m4Cpu)};*gpu=larger?(Keys){KEYS(m4ProGpu)}:(Keys){KEYS(m4Gpu)};break;
  default:*cpu=(Keys){KEYS(m5Cpu)};*gpu=(Keys){KEYS(m5Gpu)};
 }
}
// Whole-Mac power: the first key with a plausible reading wins. PSTR is "System Total" (Stats,
// Modules/Sensors/values.swift). PDTR (DC in) and PD0R (DC-in rail) are the desktop fallbacks: on
// a Mac Studio M5 Ultra, PSTR and PDTR read 0 W while PD0R follows the load (27 W idle, 181 W
// under GPU load; mactop #96 and #98, which use this order). A desktop's power supply is inside
// the case and has no battery to charge, so DC in is the whole machine. A Mac with a battery
// keeps PSTR alone, since its DC in includes charging. Not wall power either way.
static const char *powerKeys[]={"PSTR","PDTR","PD0R"};
typedef struct { double watts; const char *key; } SystemPower;
static SystemPower systemPower(BOOL desktop,SMCReader read){
 for(int i=0;i<(desktop?3:1);i++){double w=read(powerKeys[i]).value;if(isfinite(w)&&w>0&&w<=1000)return (SystemPower){w,powerKeys[i]};}
 return (SystemPower){NAN,NULL};
}
// Candidate power keys, read once when no key above works, so a problem report says which one
// that Mac has. The first three are the keys above; PSVR and PMVR are the regulator rails that
// PD0R tracks within a few watts (mactop #96); PMTR, PCPT, PZD1 and PZD2 are Stats' and mactop's
// memory, package and DRAM totals; PPBR is the battery rail (Stats). PD1R, PHPC and PMVC are
// unconfirmed guesses, worth seeing on a Mac that reads nothing.
static const char *surveyKeys[]={"PSTR","PDTR","PD0R","PD1R","PSVR","PMVR","PHPC","PPBR","PMVC","PMTR","PCPT","PZD1","PZD2"};
static NSString *typeName(uint32_t type){
 char c[5]={(char)(type>>24),(char)(type>>16),(char)(type>>8),(char)type,0};
 for(int i=0;i<4;i++)if(c[i]<32||c[i]>126)return @"other";
 return [[NSString stringWithUTF8String:c] stringByTrimmingCharactersInSet:NSCharacterSet.whitespaceCharacterSet];
}
static NSArray *powerSurvey(SMCReader read){
 NSMutableArray *rows=[NSMutableArray array];
 for(size_t i=0;i<sizeof(surveyKeys)/sizeof(*surveyKeys);i++){SMCReading r=read(surveyKeys[i]);if(!r.present)continue;
  [rows addObject:@{@"key":@(surveyKeys[i]),@"type":typeName(r.type),@"value":number(isfinite(r.value)?round(r.value*1000)/1000:NAN)}];}
 return rows;
}
// An installed battery is the sign of a laptop, found in either place. Beta 57, from a Mac Studio M5
// Ultra on macOS 27 whose energy still read nothing (PD0R 274 W in its survey, never tried): the
// mere presence of a battery service or entry isn't one. AppleSmartBattery counts only when its
// BatteryInstalled is true; an InternalBattery power source counts unless its "Is Present" is
// false, so a laptop whose service doesn't say is still caught there and keeps PSTR alone. Neither
// readable means nothing to find, so an unreadable power-source list can't keep a desktop from its
// DC-in keys. `by` names the test that decided, for the hardware snapshot and diagnostics file.
typedef struct { BOOL desktop; const char *by; } DesktopCheck;
static BOOL cfBool(id value,BOOL want){return value&&CFGetTypeID((__bridge CFTypeRef)value)==CFBooleanGetTypeID()&&[value boolValue]==want;}
// battery: nil without an AppleSmartBattery service, else its properties; sources: the power-source
// descriptions (nil when unreadable). No laptop has an Ultra chip (Mac Studio and Mac Pro only), so
// one that reads as a battery is overruled, and `by` says which test it overruled.
static DesktopCheck desktopFrom(NSDictionary *battery,NSArray *sources,const char *chip){
 BOOL ultra=strstr(chip," Ultra")!=NULL;
 if(cfBool(battery[@"BatteryInstalled"],YES))return ultra?(DesktopCheck){YES,"ultra-chip-battery-installed"}:(DesktopCheck){NO,"battery-installed"};
 for(id d in sources)
  if([d isKindOfClass:NSDictionary.class]&&[d[@"Type"] isEqual:@"InternalBattery"]&&!cfBool(d[@"Is Present"],NO))
   return ultra?(DesktopCheck){YES,"ultra-chip-internal-battery"}:(DesktopCheck){NO,"internal-battery"};
 return (DesktopCheck){YES,battery?"battery-not-installed":"no-battery"};
}
static DesktopCheck desktopMac(const char *chip){
 NSDictionary *battery=nil;NSMutableArray *sources=nil;
 io_service_t service=IOServiceGetMatchingService(kIOMainPortDefault,IOServiceMatching("AppleSmartBattery"));
 if(service){
  id installed=CFBridgingRelease(IORegistryEntryCreateCFProperty(service,CFSTR("BatteryInstalled"),kCFAllocatorDefault,0));
  battery=installed?@{@"BatteryInstalled":installed}:@{};IOObjectRelease(service);
 }
 CFTypeRef info=IOPSCopyPowerSourcesInfo();
 if(info){
  CFArrayRef list=IOPSCopyPowerSourcesList(info);sources=[NSMutableArray array];
  for(CFIndex i=0;list&&i<CFArrayGetCount(list);i++){
   CFDictionaryRef d=IOPSGetPowerSourceDescription(info,CFArrayGetValueAtIndex(list,i));
   if(d)[sources addObject:(__bridge NSDictionary *)d];
  }
  if(list)CFRelease(list);CFRelease(info);
 }
 return desktopFrom(battery,sources,chip);
}
static NSString *powerSource(){
 CFTypeRef info=IOPSCopyPowerSourcesInfo();if(!info)return @"Unknown";
 CFStringRef type=IOPSGetProvidingPowerSourceType(info);
 NSString *result=type?[(__bridge NSString *)type copy]:@"Unknown";CFRelease(info);return result;
}
// With no battery the only sources are the wall or a UPS, so one macOS won't name is AC, not unknown.
static NSString *sourceFor(BOOL desktop,NSString *reported){return desktop&&[reported isEqualToString:@"Unknown"]?@"AC Power":reported;}
static double gpuUsage(){
 io_iterator_t it=0;if(IOServiceGetMatchingServices(kIOMainPortDefault,IOServiceMatching("IOAccelerator"),&it))return NAN;
 io_object_t obj;double value=NAN;while((obj=IOIteratorNext(it))){CFTypeRef stats=IORegistryEntryCreateCFProperty(obj,CFSTR("PerformanceStatistics"),kCFAllocatorDefault,0);if(stats&&CFGetTypeID(stats)==CFDictionaryGetTypeID()){CFNumberRef v=CFDictionaryGetValue(stats,CFSTR("Device Utilization %"));if(v&&CFGetTypeID(v)==CFNumberGetTypeID())CFNumberGetValue(v,kCFNumberDoubleType,&value);}if(stats)CFRelease(stats);IOObjectRelease(obj);}IOObjectRelease(it);return value;
}
static NSArray *gpuProcesses(){
 static NSMutableDictionary *previous; static double last=0;
 double now=NSProcessInfo.processInfo.systemUptime;
 NSMutableDictionary *current=[NSMutableDictionary dictionary],*totals=[NSMutableDictionary dictionary];
 io_iterator_t roots=0;IOServiceGetMatchingServices(kIOMainPortDefault,IOServiceMatching("IOAccelerator"),&roots);io_object_t root;
 while((root=IOIteratorNext(roots))){io_iterator_t it=0;IORegistryEntryCreateIterator(root,kIOServicePlane,kIORegistryIterateRecursively,&it);io_object_t child;
  while((child=IOIteratorNext(it))){if(IOObjectConformsTo(child,"AGXDeviceUserClient")){
   NSString *who=CFBridgingRelease(IORegistryEntryCreateCFProperty(child,CFSTR("IOUserClientCreator"),kCFAllocatorDefault,0));
   NSArray *uses=CFBridgingRelease(IORegistryEntryCreateCFProperty(child,CFSTR("AppUsage"),kCFAllocatorDefault,0));uint64_t rid=0;IORegistryEntryGetRegistryEntryID(child,&rid);
   if([who isKindOfClass:NSString.class]&&[uses isKindOfClass:NSArray.class]&&uses.count){int pid=0;sscanf(who.UTF8String,"pid %d,",&pid);double total=0;BOOL valid=NO;
    for(NSDictionary *u in uses){id n=u[@"accumulatedGPUTime"];if([n isKindOfClass:NSNumber.class]){total+=[n doubleValue];valid=YES;}}
    if(pid>0&&valid){NSString *key=[NSString stringWithFormat:@"%llu",rid];current[key]=@(total);NSString *pidkey=[NSString stringWithFormat:@"%d",pid];
     NSMutableDictionary *row=totals[pidkey];if(!row){row=[@{@"pid":@(pid),@"name":[who componentsSeparatedByString:@", "].lastObject?:@"Process",@"gpu":@0,@"known":@NO} mutableCopy];totals[pidkey]=row;}
     NSNumber *old=previous[key];if(old&&total>=old.doubleValue&&now>last&&now-last<5){double pct=(total-old.doubleValue)/1e9/(now-last)*100;row[@"gpu"]=@([row[@"gpu"] doubleValue]+pct);row[@"known"]=@YES;}
    }
   }
  }IOObjectRelease(child);}IOObjectRelease(it);IOObjectRelease(root);
 }IOObjectRelease(roots);previous=current;last=now;
 NSMutableArray *rows=[NSMutableArray array];for(NSMutableDictionary *r in totals.allValues){if(![r[@"known"] boolValue])r[@"gpu"]=[NSNull null];[r removeObjectForKey:@"known"];[rows addObject:r];}return rows;
}
int main(int argc,const char **argv){
 @autoreleasepool {
  io_service_t service=IOServiceGetMatchingService(kIOMainPortDefault,IOServiceMatching("AppleSMC"));if(service){IOServiceOpen(service,mach_task_self(),0,&smc);IOObjectRelease(service);}
  char chip[128]="Apple Silicon";size_t size=sizeof(chip);sysctlbyname("machdep.cpu.brand_string",chip,&size,NULL,0);
  uint64_t memory=0;size=sizeof(memory);sysctlbyname("hw.memsize",&memory,&size,NULL,0);
  Keys cpuKeys,gpuKeys;temperatureKeys(chip,&cpuKeys,&gpuKeys);
  DesktopCheck check=desktopMac(chip);BOOL desktop=check.desktop;NSArray *survey=nil;
  host_cpu_load_info_data_t prev={0};BOOL initialized=NO;
  do {@autoreleasepool {
   host_cpu_load_info_data_t ticks;mach_msg_type_number_t count=HOST_CPU_LOAD_INFO_COUNT;double cpu=NAN;
   if(host_statistics(mach_host_self(),HOST_CPU_LOAD_INFO,(host_info_t)&ticks,&count)==KERN_SUCCESS){if(initialized){uint64_t total=0,idle=0;for(int i=0;i<CPU_STATE_MAX;i++){uint32_t delta=ticks.cpu_ticks[i]-prev.cpu_ticks[i];total+=delta;if(i==CPU_STATE_IDLE)idle=delta;}if(total)cpu=100.0*(total-idle)/total;}prev=ticks;initialized=YES;}
   vm_statistics64_data_t vm;count=HOST_VM_INFO64_COUNT;vm_size_t page;host_page_size(mach_host_self(),&page);double used=NAN,compressed=NAN,available=NAN,cached=NAN,purgeable=NAN;
   if(host_statistics64(mach_host_self(),HOST_VM_INFO64,(host_info64_t)&vm,&count)==KERN_SUCCESS){used=((double)vm.active_count+vm.inactive_count+vm.wire_count+vm.compressor_page_count-vm.purgeable_count-vm.external_page_count)*page/1073741824.0;compressed=(double)vm.compressor_page_count*page/1073741824.0;available=((double)vm.free_count+vm.inactive_count)*page/1073741824.0;cached=(double)vm.external_page_count*page/1073741824.0;purgeable=(double)vm.purgeable_count*page/1073741824.0;}
   struct xsw_usage swap;size=sizeof(swap);double swapGB=NAN;if(!sysctlbyname("vm.swapusage",&swap,&size,NULL,0))swapGB=swap.xsu_used/1073741824.0;
   NSArray *thermal=@[@"Nominal",@"Fair",@"Serious",@"Critical"];NSInteger state=[NSProcessInfo processInfo].thermalState;
   NSDictionary *data=@{@"gpuProcesses":gpuProcesses(),@"chip":@(chip),@"cpuPercent":number(cpu),@"gpuPercent":number(gpuUsage()),@"memoryUsedGB":number(used),@"memoryAvailableGB":number(available),@"cachedFilesGB":number(cached),@"purgeableGB":number(purgeable),@"memoryTotalGB":number(memory/1073741824.0),@"compressedGB":number(compressed),@"swapGB":number(swapGB),@"cpuTemp":number(average(cpuKeys.keys,cpuKeys.count)),@"gpuTemp":number(average(gpuKeys.keys,gpuKeys.count)),@"fanRPM":@[number(sensor("F0Ac")),number(sensor("F1Ac"))],@"thermal":state<4?thermal[state]:@"Unknown",@"at":@([[NSDate date] timeIntervalSince1970])};
   // An internal system-power reading, not calibrated wall draw.
   SystemPower power=systemPower(desktop,smcRead);NSMutableDictionary *withPower=[data mutableCopy];
   withPower[@"systemWatts"]=number(power.watts);
   withPower[@"systemPowerKey"]=power.key?@(power.key):(id)[NSNull null];
   if(power.key)survey=nil;else{if(!survey)survey=powerSurvey(smcRead);withPower[@"powerSurvey"]=survey;}
   withPower[@"powerSource"]=sourceFor(desktop,powerSource());
   // Whether the DC-in keys were allowed, and which battery test said so.
   withPower[@"desktop"]=@(desktop);withPower[@"desktopBy"]=@(check.by);
   NSData *json=[NSJSONSerialization dataWithJSONObject:withPower options:0 error:NULL];fwrite(json.bytes,1,json.length,stdout);fputc('\n',stdout);fflush(stdout);
  }if(argc>1)break;sleep(1);}while(getppid()!=1);
  if(smc)IOServiceClose(smc);
 }
 return 0;
}
