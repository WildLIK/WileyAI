package ru.wildlik.wileyai.mobile;

import android.content.Context;
import android.net.Uri;
import android.security.keystore.KeyGenParameterSpec;
import android.security.keystore.KeyProperties;
import android.util.Base64;

import org.json.JSONArray;
import org.json.JSONObject;

import java.nio.charset.StandardCharsets;
import java.security.KeyStore;

import javax.crypto.Cipher;
import javax.crypto.KeyGenerator;
import javax.crypto.SecretKey;
import javax.crypto.spec.GCMParameterSpec;

/** Keeps the v1 pairing ciphertext and Keystore alias compatible with 0.2.0. */
final class SettingsRepository implements CloudProfileRoutes.Access {
    private static final String KEY_ALIAS = "wileyai.mobile.connection.v1";
    private static final String CLOUD_VAULT="cloud_profiles_v1",CLOUD_STAMP="cloud_selection_v1";
    private static final int MAX_CLOUD_PROFILES=12;
    private static final Object CLOUD_LOCK=new Object();
    record CloudProfile(String id,String revision,String label,String endpoint,String model,boolean authenticated,boolean selected) {}
    final android.content.SharedPreferences preferences;
    SettingsRepository(Context context) { this(context,"wiley-mobile"); }
    SettingsRepository(Context context,String name) { preferences = context.getSharedPreferences(name, Context.MODE_PRIVATE); }
    String theme() { return preferences.getString("theme", "system"); }
    void theme(String value) { preferences.edit().putString("theme", value).apply(); }
    private SecretKey key() throws Exception {
        KeyStore store = KeyStore.getInstance("AndroidKeyStore"); store.load(null);
        if (store.containsAlias(KEY_ALIAS)) return (SecretKey) store.getKey(KEY_ALIAS, null);
        KeyGenerator generator = KeyGenerator.getInstance(KeyProperties.KEY_ALGORITHM_AES, "AndroidKeyStore");
        generator.init(new KeyGenParameterSpec.Builder(KEY_ALIAS, KeyProperties.PURPOSE_ENCRYPT | KeyProperties.PURPOSE_DECRYPT)
                .setBlockModes(KeyProperties.BLOCK_MODE_GCM).setEncryptionPaddings(KeyProperties.ENCRYPTION_PADDING_NONE).setKeySize(256).build());
        return generator.generateKey();
    }
    void saveProfile(JSONObject value) throws Exception {
        Cipher cipher = Cipher.getInstance("AES/GCM/NoPadding"); cipher.init(Cipher.ENCRYPT_MODE, key());
        byte[] encrypted = cipher.doFinal(value.toString().getBytes(StandardCharsets.UTF_8));
        byte[] iv = cipher.getIV(), combined = new byte[iv.length + encrypted.length];
        System.arraycopy(iv, 0, combined, 0, iv.length); System.arraycopy(encrypted, 0, combined, iv.length, encrypted.length);
        if (!preferences.edit().putString("connection", Base64.encodeToString(combined, Base64.NO_WRAP)).commit())
            throw new Exception("Не удалось сохранить подключение на телефоне");
    }
    JSONObject readProfile() throws Exception {
        String encoded = preferences.getString("connection", "");
        if (encoded.isEmpty()) return null;
        byte[] combined = Base64.decode(encoded, Base64.DEFAULT);
        if (combined.length < 29) throw new Exception();
        byte[] iv = new byte[12], encrypted = new byte[combined.length - 12];
        System.arraycopy(combined, 0, iv, 0, 12); System.arraycopy(combined, 12, encrypted, 0, encrypted.length);
        Cipher cipher = Cipher.getInstance("AES/GCM/NoPadding"); cipher.init(Cipher.DECRYPT_MODE, key(), new GCMParameterSpec(128, iv));
        JSONObject value = new JSONObject(new String(cipher.doFinal(encrypted), StandardCharsets.UTF_8));
        validateProfile(value, true); return value;
    }
    private JSONObject readLegacyCloud() throws Exception {
        String encoded=preferences.getString("cloud_connection","");if(encoded.isEmpty())return null;
        byte[] combined=Base64.decode(encoded,Base64.DEFAULT);if(combined.length<29)throw new Exception("Повреждено облачное подключение");
        Cipher cipher=Cipher.getInstance("AES/GCM/NoPadding");cipher.init(Cipher.DECRYPT_MODE,key(),new GCMParameterSpec(128,java.util.Arrays.copyOfRange(combined,0,12)));
        JSONObject value=new JSONObject(new String(cipher.doFinal(java.util.Arrays.copyOfRange(combined,12,combined.length)),StandardCharsets.UTF_8));CloudChat.validate(value);return value;
    }

    JSONObject readCloud() throws Exception {
        synchronized(CLOUD_LOCK){
            var vault=cloudVault();
            return cloudEntry(vault,vault.getString("selected"));
        }
    }

    java.util.List<CloudProfile> cloudProfiles()throws Exception{
        synchronized(CLOUD_LOCK){
            JSONObject vault=cloudVault();
            String selected=vault.getString("selected");
            JSONArray entries=vault.getJSONArray("profiles");
            var result=new java.util.ArrayList<CloudProfile>(entries.length());
            for(int i=0;i<entries.length();i++){
                JSONObject entry=entries.getJSONObject(i);
                result.add(new CloudProfile(entry.getString("id"),entry.getString("revision"),entry.getString("label"),
                    entry.getString("endpoint"),entry.getString("model"),!entry.getString("key").isEmpty(),entry.getString("id").equals(selected)));
            }
            return java.util.List.copyOf(result);
        }
    }

    CloudProfile saveCloudProfile(CloudProfile expected,String label,String endpoint,String model,String entered,boolean keyless)throws Exception{
        synchronized(CLOUD_LOCK){
            if(label.isBlank()||label.length()>64||label.codePoints().anyMatch(Character::isISOControl))
                throw new IllegalArgumentException("Введите название профиля до 64 символов.");
            var vault=cloudVault();
            String selected=vault.getString("selected");
            JSONArray entries=vault.getJSONArray("profiles");
            JSONObject old=expected==null?null:requiredCloudProfile(vault,expected);
            if(old==null&&entries.length()>=MAX_CLOUD_PROFILES)throw new IllegalArgumentException("Можно сохранить до 12 подключений.");
            String credential=CloudProfilePolicy.credential(old==null?null:old.getString("endpoint"),old==null?"":old.getString("key"),endpoint,entered,keyless);
            JSONObject updated=new JSONObject().put("label",label).put("endpoint",endpoint).put("model",model).put("key",credential);
            CloudChat.validate(updated);
            String id=old==null?java.util.UUID.randomUUID().toString():old.getString("id");
            boolean changed=old==null||!endpoint.equals(old.getString("endpoint"))||!model.equals(old.getString("model"))||!credential.equals(old.getString("key"));
            String revision=changed?java.util.UUID.randomUUID().toString():old.getString("revision");
            updated.put("id",id).put("revision",revision).put("native_tools_verified",!changed&&old.optBoolean("native_tools_verified",false));
            if(!changed&&old.has("fallback"))updated.put("fallback",old.getJSONObject("fallback"));
            if(old==null)entries.put(updated);else entries.put(cloudIndex(entries,id),updated);
            var editor=preferences.edit();
            if(changed&&id.equals(selected))editor.putBoolean("cloud_enabled",false);
            writeCloud(vault,editor);
            return new CloudProfile(id,revision,label,endpoint,model,!credential.isEmpty(),id.equals(selected));
        }
    }

    void enableCloudProfile(CloudProfile expected)throws Exception{
        synchronized(CLOUD_LOCK){
            JSONObject vault=cloudVault();
            requiredCloudProfile(vault,expected);
            vault.put("selected",expected.id());
            writeCloud(vault,preferences.edit().putBoolean("cloud_enabled",true).putBoolean("gateway_enabled",false).putBoolean("account_enabled",false));
        }
    }

    void deleteCloudProfile(CloudProfile expected)throws Exception{
        synchronized(CLOUD_LOCK){
            JSONObject vault=cloudVault();
            requiredCloudProfile(vault,expected);
            JSONArray entries=vault.getJSONArray("profiles");
            entries.remove(cloudIndex(entries,expected.id()));
            var editor=preferences.edit();
            if(expected.id().equals(vault.getString("selected"))){vault.put("selected","");editor.putBoolean("cloud_enabled",false);}
            if(expected.id().equals(CloudProfilePolicy.LEGACY))editor.remove("cloud_connection");
            writeCloud(vault,editor);
        }
    }

    String cloudStamp(){return preferences.getString(CLOUD_STAMP,CloudProfilePolicy.LEGACY);}

    boolean cloudCurrent(String expected){
        return CloudProfilePolicy.isCurrent(expected,cloudStamp(),preferences.getBoolean("cloud_enabled",false),
            preferences.getBoolean("gateway_enabled",false),preferences.getBoolean("account_enabled",false));
    }

    boolean cloudCurrent(String expected,JSONObject config){
        return config!=null&&expected.equals(CloudProfilePolicy.stamp(config.optString("id"),config.optString("revision")))&&cloudCurrent(expected);
    }

    CloudProfileRoutes.Plan cloudReserves(CloudProfile owner)throws Exception{
        synchronized(CLOUD_LOCK){
            var vault=cloudVault();
            return CloudProfileRoutes.plan(requiredCloudProfile(vault,owner),vault.getJSONArray("profiles"));
        }
    }

    void saveCloudReserves(CloudProfile owner,String seenGrant,java.util.List<CloudProfile> authorized)throws Exception{
        synchronized(CLOUD_LOCK){
            var vault=cloudVault();
            var entry=requiredCloudProfile(vault,owner);
            if(!seenGrant.equals(CloudProfileRoutes.plan(entry,vault.getJSONArray("profiles")).grant()))
                throw new IllegalStateException("Настройка резерва изменилась. Откройте её снова.");
            var profiles=new JSONArray();
            var seen=new java.util.HashSet<String>();
            seen.add(owner.id());
            for(var profile:authorized){
                requiredCloudProfile(vault,profile);
                if(!seen.add(profile.id()))throw new IllegalArgumentException("Профиль указан повторно.");
                profiles.put(new JSONObject().put("id",profile.id()).put("revision",profile.revision()));
            }
            entry.put("fallback",new JSONObject().put("revision",java.util.UUID.randomUUID().toString()).put("profiles",profiles));
            writeCloud(vault,preferences.edit());
        }
    }

    public CloudProfileRoutes.Plan plan(String selection)throws Exception{
        synchronized(CLOUD_LOCK){
            var vault=cloudVault();
            var primary=cloudEntry(vault,vault.getString("selected"));
            if(!cloudCurrent(selection,primary))throw new IllegalStateException("Прямое подключение изменилось или выключено.");
            return CloudProfileRoutes.plan(primary,vault.getJSONArray("profiles"));
        }
    }

    public JSONObject resolve(CloudProfileRoutes.Plan expected,CloudProfileRoutes.Target target)throws Exception{
        synchronized(CLOUD_LOCK){
            var vault=cloudVault();
            var primary=cloudEntry(vault,vault.getString("selected"));
            if(!cloudCurrent(expected.primary(),primary))throw new IllegalStateException("Прямое подключение изменилось или выключено.");
            return CloudProfileRoutes.resolve(expected,target,primary,vault.getJSONArray("profiles"));
        }
    }

    void saveCloudVerification(String expected,boolean verified)throws Exception{
        synchronized(CLOUD_LOCK){
            JSONObject vault=cloudVault(),selected=cloudEntry(vault,vault.getString("selected"));
            if(!cloudCurrent(expected,selected))throw new IllegalStateException("Подключение изменилось. Проверка не применена.");
            selected.put("native_tools_verified",verified);
            writeCloud(vault,preferences.edit());
        }
    }

    String cloudCatalogKey(CloudProfile expected,String endpoint,String entered,boolean keyless)throws Exception{
        synchronized(CLOUD_LOCK){
            JSONObject old=expected==null?null:requiredCloudProfile(cloudVault(),expected);
            return CloudProfilePolicy.credential(old==null?null:old.getString("endpoint"),old==null?"":old.getString("key"),endpoint,entered,keyless);
        }
    }

    private JSONObject cloudVault()throws Exception{
        JSONObject vault=readSecret(CLOUD_VAULT);
        if(vault!=null){
            JSONArray entries=vault.getJSONArray("profiles");
            if(vault.getInt("version")!=1||entries.length()>MAX_CLOUD_PROFILES)throw new IllegalStateException("Некорректный список подключений.");
            var ids=new java.util.HashSet<String>();
            for(int i=0;i<entries.length();i++){
                JSONObject e=entries.getJSONObject(i);
                if(!ids.add(e.getString("id")))throw new IllegalStateException("Профиль API повторяется.");
                CloudChat.validate(e);
            }
            String selected=vault.getString("selected");
            if(!selected.isEmpty()&&!ids.contains(selected))throw new IllegalStateException("Выбранный профиль недоступен.");
            return vault;
        }
        JSONObject legacy=readLegacyCloud();
        var profiles=new JSONArray();
        if(legacy!=null)profiles.put(legacy.put("id",CloudProfilePolicy.LEGACY).put("label","Исходное подключение").put("revision",""));
        return new JSONObject().put("version",1).put("selected",legacy==null?"":CloudProfilePolicy.LEGACY).put("profiles",profiles);
    }

    private static int cloudIndex(JSONArray entries,String id)throws Exception{
        for(int i=0;i<entries.length();i++)if(entries.getJSONObject(i).getString("id").equals(id))return i;
        return -1;
    }

    private static JSONObject cloudEntry(JSONObject vault,String id)throws Exception{
        JSONArray entries=vault.getJSONArray("profiles");
        int index=cloudIndex(entries,id);
        return index<0?null:entries.getJSONObject(index);
    }

    private static JSONObject requiredCloudProfile(JSONObject vault,CloudProfile expected)throws Exception{
        JSONObject value=cloudEntry(vault,expected.id());
        if(value==null||!value.getString("revision").equals(expected.revision()))
            throw new IllegalStateException("Профиль изменился. Откройте его снова.");
        return value;
    }

    private void writeCloud(JSONObject vault,android.content.SharedPreferences.Editor writer)throws Exception{
        JSONObject selected=cloudEntry(vault,vault.getString("selected"));
        String stamp=selected==null?"":CloudProfilePolicy.stamp(selected.getString("id"),selected.getString("revision"));
        if(!writer.putString(CLOUD_VAULT,encryptSecret(CLOUD_VAULT,vault)).putString(CLOUD_STAMP,stamp).commit())
            throw new IllegalStateException("Не удалось сохранить защищённый профиль API.");
    }
    private void saveSecret(String name,JSONObject value)throws Exception{
        if(!preferences.edit().putString(name,encryptSecret(name,value)).commit())throw new Exception("Не удалось сохранить защищённую настройку Gateway.");
    }
    private String encryptSecret(String name,JSONObject value)throws Exception{
        Cipher cipher=Cipher.getInstance("AES/GCM/NoPadding");cipher.init(Cipher.ENCRYPT_MODE,key());cipher.updateAAD(name.getBytes(StandardCharsets.UTF_8));byte[] iv=cipher.getIV(),encrypted=cipher.doFinal(value.toString().getBytes(StandardCharsets.UTF_8)),combined=new byte[iv.length+encrypted.length];System.arraycopy(iv,0,combined,0,iv.length);System.arraycopy(encrypted,0,combined,iv.length,encrypted.length);
        return Base64.encodeToString(combined,Base64.NO_WRAP);
    }
    private JSONObject readSecret(String name)throws Exception{
        String encoded=preferences.getString(name,"");if(encoded.isEmpty())return null;byte[] combined=Base64.decode(encoded,Base64.DEFAULT);if(combined.length<29)throw new Exception("Повреждена настройка Gateway.");Cipher cipher=Cipher.getInstance("AES/GCM/NoPadding");cipher.init(Cipher.DECRYPT_MODE,key(),new GCMParameterSpec(128,java.util.Arrays.copyOfRange(combined,0,12)));cipher.updateAAD(name.getBytes(StandardCharsets.UTF_8));return new JSONObject(new String(cipher.doFinal(java.util.Arrays.copyOfRange(combined,12,combined.length)),StandardCharsets.UTF_8));
    }
    void saveGateway(JSONObject value,boolean disable)throws Exception{new GatewayWire(value.getString("url"),value.getString("token"));saveSecret("gateway_profile",value);if(disable)preferences.edit().putBoolean("gateway_enabled",false).commit();}
    JSONObject readGateway()throws Exception{return readSecret("gateway_profile");}
    void saveGatewayPending(JSONObject value)throws Exception{saveSecret("gateway_pending",value);}
    JSONObject readGatewayPending()throws Exception{return readSecret("gateway_pending");}
    void clearGatewayPending(){preferences.edit().remove("gateway_pending").apply();}
    void saveAccount(JSONObject value)throws Exception{saveSecret("chatgpt_account",value);}
    JSONObject readAccount()throws Exception{return readSecret("chatgpt_account");}
    void clearAccount(){preferences.edit().remove("chatgpt_account").putBoolean("account_enabled",false).apply();}

    static boolean privateIp(String host) {
        return PinnedTls.privateIp(host, false);
    }
    static void validateProfile(JSONObject value, boolean token) throws Exception {
        JSONArray hosts = value.getJSONArray("hosts");
        if (hosts.length() == 0 || hosts.length() > 12 || value.getInt("port") != 48443 || !value.getString("fingerprint").matches("[a-f0-9]{64}")) throw new Exception("Некорректная ссылка подключения");
        for (int i = 0; i < hosts.length(); i++) if (!privateIp(hosts.getString(i))) throw new Exception("Нужен адрес локальной сети или Tailscale");
        if (token && !value.getString("token").matches("[A-Za-z0-9_-]{32,128}")) throw new Exception("Повреждено сохранённое подключение");
    }
    static JSONObject parsePair(String value) throws Exception {
        Uri uri = Uri.parse(value.trim());
        if (!"wileyai".equals(uri.getScheme()) || !"pair".equals(uri.getHost()) || (uri.getPath() != null && !uri.getPath().isEmpty()) || uri.getFragment() != null)
            throw new Exception("Ссылка подключения должна начинаться с wileyai://pair");
        String host = uri.getQueryParameter("host"), rest = uri.getQueryParameter("addresses"), pin = uri.getQueryParameter("fingerprint"), code = uri.getQueryParameter("code");
        String port = uri.getQueryParameter("port");
        if (host == null || pin == null || code == null || port == null || !code.matches("[A-Za-z0-9_-]{20,128}")) throw new Exception("В ссылке не хватает данных подключения");
        JSONArray hosts = new JSONArray(); hosts.put(host);
        if (rest != null && !rest.isEmpty()) for (String item : rest.split(",")) if (!item.equals(host)) hosts.put(item);
        JSONObject result = new JSONObject().put("hosts", hosts).put("port", Integer.parseInt(port)).put("fingerprint", pin).put("code", code);
        validateProfile(result, false); return result;
    }
}
