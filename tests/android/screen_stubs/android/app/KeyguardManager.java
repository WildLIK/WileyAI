package android.app;

public class KeyguardManager {
    public boolean locked, showing;
    public boolean isDeviceLocked(){return locked;}
    public boolean isKeyguardLocked(){return showing;}
}
