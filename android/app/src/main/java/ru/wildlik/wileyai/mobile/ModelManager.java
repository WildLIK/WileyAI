package ru.wildlik.wileyai.mobile;

import android.content.Context;
import org.json.*;

/** Modes are independent. Existing cloud/Gateway profiles stay intact when local is selected. */
final class ModelManager {
    private final Context context;private final SettingsRepository settings;
    ModelManager(Context context){this.context=context;settings=new SettingsRepository(context);}
    BrainProvider.Kind selected(){if(settings.preferences.getBoolean("gateway_enabled",false))return BrainProvider.Kind.REMOTE_GATEWAY;if(settings.preferences.getBoolean("account_enabled",false))return BrainProvider.Kind.ACCOUNT_OAUTH;if(settings.preferences.getBoolean("cloud_enabled",false)){try{JSONObject profile=settings.readCloud();return profile!=null&&profile.optString("key").isEmpty()?BrainProvider.Kind.DIRECT_CLOUD:BrainProvider.Kind.OFFICIAL_API;}catch(Exception error){return BrainProvider.Kind.OFFICIAL_API;}}return BrainProvider.Kind.LOCAL;}
    void local(){settings.preferences.edit().putBoolean("cloud_enabled",false).putBoolean("gateway_enabled",false).putBoolean("account_enabled",false).apply();}
    boolean automatic(){return settings.preferences.getBoolean("brain_auto_route",false)&&selected()!=BrainProvider.Kind.REMOTE_GATEWAY;}
    boolean automaticExternalAllowed(String binding){
        return automatic()&&!binding.isEmpty()&&binding.equals(settings.preferences.getString("brain_auto_consent_binding",""));
    }
    boolean reserveLocal() { return automatic() && settings.preferences.getBoolean("brain_reserve_local", false); }
    ProviderStatus.Code readiness() {
        try {
            return switch (selected()) {
                case LOCAL -> localAvailable() ? ProviderStatus.Code.READY : ProviderStatus.Code.MODEL_MISSING;
                case ACCOUNT_OAUTH -> settings.readAccount() == null ? ProviderStatus.Code.AUTHORIZATION
                        : binding().endsWith(":") ? ProviderStatus.Code.MODEL_MISSING : ProviderStatus.Code.UNKNOWN;
                case REMOTE_GATEWAY, DIRECT_CLOUD, OFFICIAL_API ->
                        binding().isBlank() ? ProviderStatus.Code.CONFIGURATION : ProviderStatus.Code.UNKNOWN;
            };
        } catch (Exception invalid) { return ProviderStatus.Code.CONFIGURATION; }
    }
    boolean localAvailable() throws java.io.IOException {
        return LlmModels.readActive(context.getFilesDir().toPath().resolve("llm-models"))!=null;
    }
    boolean online(){
        android.net.ConnectivityManager network=context.getSystemService(android.net.ConnectivityManager.class);
        if(network==null)return false;
        android.net.NetworkCapabilities capabilities=network.getNetworkCapabilities(network.getActiveNetwork());
        return capabilities!=null&&capabilities.hasCapability(android.net.NetworkCapabilities.NET_CAPABILITY_INTERNET);
    }
    String label(){try{return switch(selected()){case LOCAL->LlmModels.readActive(context.getFilesDir().toPath().resolve("llm-models"))==null?"Локальная модель не установлена":"Телефон · Qwen3 0.6B";case DIRECT_CLOUD,OFFICIAL_API->"Прямое облако · "+settings.readCloud().optString("model");case ACCOUNT_OAUTH->"ChatGPT · "+(settings.readAccount()==null?"вход требуется":settings.readAccount().optString("model_name","выберите модель"));case REMOTE_GATEWAY->"Gateway · "+settings.readGateway().optString("model_name","выберите модель");};}catch(Exception error){return "Проверьте настройку мозга";}}
    String binding(){try{return switch(selected()){case LOCAL->"local";case DIRECT_CLOUD,OFFICIAL_API->{JSONObject value=settings.readCloud();yield cloudBinding(value);}case REMOTE_GATEWAY->{JSONObject value=settings.readGateway();yield value==null?"":selected()+":"+value.getString("url")+":"+value.getString("connection_id")+":"+value.optString("model_id");}case ACCOUNT_OAUTH->{JSONObject value=settings.readAccount();yield value==null?"":"chatgpt-account:"+value.optString("subject")+":"+value.optString("model_id");}};}catch(Exception error){return "";}}
    private static String cloudBinding(JSONObject value)throws JSONException{
        if(value==null)return "";
        BrainProvider.Kind source=value.optString("key").isEmpty()?BrainProvider.Kind.DIRECT_CLOUD:BrainProvider.Kind.OFFICIAL_API;
        String revision=value.optString("revision");
        return source+":"+value.getString("endpoint")+":"+value.getString("model")
            +(revision.isEmpty()?"":":profile:"+CloudProfilePolicy.stamp(value.optString("id"),revision));
    }
    static boolean direct(BrainProvider.Kind kind){return kind==BrainProvider.Kind.DIRECT_CLOUD||kind==BrainProvider.Kind.OFFICIAL_API;}
    String cloudStamp(){return settings.cloudStamp();}
    boolean cloudCurrent(String stamp){return settings.cloudCurrent(stamp);}
    BrainProvider createDirect(BrainProvider.Kind kind,String selection)throws Exception{
        JSONObject value=settings.readCloud();
        if(!direct(kind)||!settings.cloudCurrent(selection,value))throw new IllegalStateException("Облачное подключение изменилось или выключено.");
        CloudChat.Connector direct=address->(java.net.HttpURLConnection)new java.net.URL(address).openConnection(java.net.Proxy.NO_PROXY);
        return kind==BrainProvider.Kind.DIRECT_CLOUD?new DirectCloudProvider(value,settings,selection,direct):new OfficialAPIProvider(value,settings,selection,direct);
    }
    boolean toolsAllowed(){return settings.preferences.getBoolean("brain_tools_enabled",true)&&(selected()==BrainProvider.Kind.LOCAL||(!binding().isEmpty()&&binding().equals(settings.preferences.getString("brain_tool_consent_binding",""))));}
    BrainProvider create(BrainProvider.Kind kind)throws Exception{return switch(kind){
        case LOCAL->new LocalProvider(context);
        case DIRECT_CLOUD,OFFICIAL_API->createDirect(kind,settings.cloudStamp());
        case REMOTE_GATEWAY->{JSONObject value=settings.readGateway();if(value==null||value.optString("connection_id").isEmpty())throw new Exception("Выберите модель дополнительного Gateway.");yield new RemoteGatewayProvider(value);}
        case ACCOUNT_OAUTH->new AccountOAuthProvider(settings);
    };}
}
