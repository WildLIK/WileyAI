// Windows QA meter. Run only with consent and the intended default microphone.
// Output: QPC in 100 ns units, position, frames, flags, and two filtered levels (dB).
// cl /std:c++17 /EHsc /O2 voice-level.cpp ole32.lib uuid.lib
#define NOMINMAX
#include <cstdlib>
#include <windows.h>
#include <mmdeviceapi.h>
#include <audioclient.h>
#include <ksmedia.h>
#include <wrl/client.h>
#include <cmath>
#include <cstdio>
#include <algorithm>
using Microsoft::WRL::ComPtr;
#define OK(call) do { HRESULT hr = call; if (FAILED(hr)) { fprintf(stderr,"ERR %d %08lX\n",__LINE__,(unsigned long)hr); return 1; } } while(0)
int main(int argc,char** argv){
    char* end=nullptr;
    long seconds=argc==2?std::strtol(argv[1], &end, 10):0;
    if(seconds<1 || seconds>1800 || !end || *end) {
        fprintf(stderr,"Specify 1..1800 seconds for an authorized microphone test.\n");
        return 64;
    }
    OK(CoInitializeEx(nullptr,COINIT_MULTITHREADED));
    ComPtr<IMMDeviceEnumerator> en;
    ComPtr<IMMDevice> dev;
    ComPtr<IAudioClient2> cl;
    ComPtr<IAudioCaptureClient> cap;
    OK(CoCreateInstance(__uuidof(MMDeviceEnumerator),nullptr,CLSCTX_ALL,IID_PPV_ARGS(&en)));
    OK(en->GetDefaultAudioEndpoint(eCapture,eConsole,&dev));
    OK(dev->Activate(__uuidof(IAudioClient2),CLSCTX_ALL,nullptr,(void**)cl.GetAddressOf()));
    AudioClientProperties props={sizeof(AudioClientProperties),FALSE,AudioCategory_Other,AUDCLNT_STREAMOPTIONS_RAW};
    OK(cl->SetClientProperties(&props));
    WAVEFORMATEX *mix=nullptr;
    OK(cl->GetMixFormat(&mix));
    if (mix->nSamplesPerSec!=48000 || mix->nChannels!=2 || mix->wBitsPerSample!=32 ||
        !(mix->wFormatTag==WAVE_FORMAT_IEEE_FLOAT || (mix->wFormatTag==WAVE_FORMAT_EXTENSIBLE &&
        IsEqualGUID(((WAVEFORMATEXTENSIBLE*)mix)->SubFormat,KSDATAFORMAT_SUBTYPE_IEEE_FLOAT))))return 2;
    OK(cl->Initialize(AUDCLNT_SHAREMODE_SHARED,0,500000,0,mix,nullptr));
    CoTaskMemFree(mix);
    OK(cl->GetService(IID_PPV_ARGS(&cap)));
    OK(cl->Start());
    DWORD until=GetTickCount()+1000*seconds;
    double low[2]={},hi[2]={};
    while ((LONG)(until-GetTickCount())>0) {
        UINT32 n=0;
        OK(cap->GetNextPacketSize(&n));
        if(!n){Sleep(2);continue;}
        BYTE *data=nullptr; DWORD flags=0; UINT64 pos=0,stamp=0;
        OK(cap->GetBuffer(&data,&n,&flags,&pos,&stamp));
        double power[2]={};
        for(UINT32 i=0;i<n;++i)for(int c=0;c<2;++c) {
            double x=(flags&AUDCLNT_BUFFERFLAGS_SILENT)?0:((float*)data)[2*i+c];
            low[c]+=.032*(x-low[c]);
            hi[c]+=.46*(x-low[c]-hi[c]);
            power[c]+=hi[c]*hi[c];
        }
        OK(cap->ReleaseBuffer(n));
        printf("%llu %llu %u %lu %.2f %.2f\n",stamp,pos,n,flags,10*log10(power[0]/n+1e-12),10*log10(power[1]/n+1e-12));
        fflush(stdout);
    }
    OK(cl->Stop());
    return 0;
}
