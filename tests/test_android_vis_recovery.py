"""Exercise the actual service callbacks across fresh JVMs, without changing Android roles."""
from pathlib import Path
import shutil
import subprocess

import pytest


def test_vis_recovery_requires_new_system_binding(tmp_path):
    javac, java = shutil.which("javac"), shutil.which("java")
    if not javac or not java:
        pytest.skip("JDK required")
    package = "ru/wildlik/wileyai/mobile"
    src = Path(__file__).resolve().parents[1] / "android/app/src/main/java" / package
    files = [src / "WileyVoiceService.java", src / "VisLifecycle.java"]
    stubs = {
        "android/content/Context": "public class Context {}",
        "android/content/ComponentName": "public record ComponentName(Context c, Class<?> type) {}",
        "android/content/Intent": "public class Intent {}",
        "android/os/Bundle": """public class Bundle {
            public void putBoolean(String key,boolean b){}
            public void putLong(String key,long n){}
            public long getLong(String key){return 0;}
        }""",
        "android/os/IBinder": "public interface IBinder {}",
        "android/service/voice/VoiceInteractionSession": """public class VoiceInteractionSession {
            public static final int SHOW_WITH_ASSIST=1, SHOW_WITH_SCREENSHOT=2;
        }""",
        "android/service/voice/VoiceInteractionService": """
            import android.content.*;
            import android.os.*;
            public class VoiceInteractionService extends Context {
                public static boolean selected=true;
                public static boolean lostBinder;
                public static boolean isActiveService(Context c, ComponentName n){return selected;}
                public void onCreate(){}
                public IBinder onBind(Intent intent){return intent == null ? null : new IBinder(){};}
                public boolean onUnbind(Intent intent){return false;}
                public void onReady(){}
                public void onShutdown(){}
                public void onDestroy(){}
                public void onShowSessionFailed(Bundle b){}
                public void onLaunchVoiceAssistFromKeyguard(){}
                public void setDisabledShowContext(int mask){if(mask!=3)throw new AssertionError();}
                public void showSession(Bundle args,int flags){
                    if(lostBinder)throw new IllegalStateException();
                }
            }""",
        package + "/VisProbe": """
            import android.content.*;
            import java.util.*;
            class DiagnosticJournal {
                enum Event { VIS_CREATE, VIS_BIND, VIS_READY, VIS_READY_IGNORED, VIS_CALL_FAILED,
                             VIS_SHUTDOWN, VIS_UNBIND, VIS_DESTROY }
            }
            class DiagnosticLog {
                static List<String> events=new ArrayList<>();
                static void lifecycle(DiagnosticJournal.Event e,int value){events.add(e.name());}
            }
            class HandsFreeService {
                static int starts, lost, recovery;
                static void bindingReady(Context c){
                    if(!WileyVoiceService.ready())throw new AssertionError();
                    starts++;
                }
                static void bindingLost(){lost++;}
                static void recover(Context c,boolean manual){recovery++;}
                static void sessionFailed(long id){}
            }
            public class VisProbe {
                static void check(boolean ok){if(!ok)throw new AssertionError(DiagnosticLog.events);}
                public static void main(String[] args) {
                    check(!WileyVoiceService.ready() && !WileyVoiceService.binderProvided());
                    check(WileyVoiceService.selected(new Context()) && !WileyVoiceService.invoke());
                    if(args[0].equals("no_delivery")){
                        check(DiagnosticLog.events.isEmpty() && HandsFreeService.starts==0);
                        return;
                    }
                    var service=new WileyVoiceService();
                    var intent=new Intent();
                    service.onCreate();
                    if(args[0].equals("null_binding")){
                        check(service.onBind(null)==null && !WileyVoiceService.binderProvided());
                        service.onReady();
                        check(!WileyVoiceService.ready() && HandsFreeService.starts==0);
                        check(DiagnosticLog.events.equals(List.of("VIS_CREATE","VIS_READY_IGNORED")));
                        service.onBind(intent);
                        service.onReady();
                        check(WileyVoiceService.ready() && HandsFreeService.starts==1);
                        return;
                    }
                    check(service.onBind(intent)!=null && WileyVoiceService.binderProvided());
                    check(!WileyVoiceService.ready() && HandsFreeService.starts==0);
                    if(args[0].equals("interrupted"))return; // process exits without onDestroy
                    service.onReady();
                    check(DiagnosticLog.events.equals(List.of("VIS_CREATE","VIS_BIND","VIS_READY")));
                    check(HandsFreeService.starts==1 && WileyVoiceService.invoke());
                    if(args[0].equals("binder_call_failure")){
                        android.service.voice.VoiceInteractionService.lostBinder=true;
                        check(!WileyVoiceService.invoke() && !WileyVoiceService.ready());
                        check(HandsFreeService.starts==1 && HandsFreeService.lost==1);
                        service.onReady();
                        check(HandsFreeService.starts==1 && !WileyVoiceService.ready());
                        service.onUnbind(intent);
                        service.onBind(intent);
                        service.onReady();
                        android.service.voice.VoiceInteractionService.lostBinder=false;
                        check(HandsFreeService.starts==2 && HandsFreeService.lost==1 && WileyVoiceService.invoke());
                        return;
                    }
                    service.onReady();
                    check(HandsFreeService.starts==1 && HandsFreeService.recovery==1);
                    service.onUnbind(intent);
                    check(!WileyVoiceService.ready() && !WileyVoiceService.binderProvided());
                    service.onReady();
                    check(HandsFreeService.starts==1 && HandsFreeService.lost==1);
                    service.onBind(intent);
                    service.onReady();
                    check(WileyVoiceService.ready() && HandsFreeService.starts==2);
                    var next=new WileyVoiceService();
                    next.onCreate();
                    next.onBind(intent);
                    next.onReady();
                    service.onShutdown();
                    service.onDestroy();
                    check(WileyVoiceService.ready() && HandsFreeService.lost==1);
                    next.onShutdown();
                    next.onDestroy();
                    check(!WileyVoiceService.ready() && HandsFreeService.lost==2);
                }
            }""",
    }
    for path, code in stubs.items():
        name = tmp_path / (path + ".java")
        name.parent.mkdir(exist_ok=True, parents=True)
        namespace = path.rsplit("/", 1)[0].replace("/", ".")
        name.write_text(f"package {namespace};\n{code}", encoding="utf-8")
        files.append(name)
    subprocess.run([javac, "-encoding", "UTF-8", "-d", tmp_path, *files], check=True, timeout=45)
    for scenario in ("interrupted", "no_delivery", "null_binding", "binder_call_failure", "rebound"):
        subprocess.run([java, "-cp", tmp_path, "ru.wildlik.wileyai.mobile.VisProbe", scenario],
                       check=True, timeout=15)
