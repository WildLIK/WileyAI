package ru.wildlik.wileyai.mobile;

import org.json.JSONObject;

/** A documented keyless endpoint, configured explicitly. No hidden proxy or invented free service. */
final class DirectCloudProvider extends OfficialAPIProvider {
    DirectCloudProvider(JSONObject config)throws Exception{super(config);if(!config.optString("key").isEmpty())throw new IllegalArgumentException("Источник требует credential: выберите API или поддержанный вход аккаунтом.");}
    DirectCloudProvider(JSONObject config,CloudProfileRoutes.Access profiles,String selection,CloudChat.Connector connector)throws Exception{
        super(config,profiles,selection,connector);
        if(!config.optString("key").isEmpty())throw new IllegalArgumentException("Профиль больше не является подключением без ключа.");
    }
    public Kind kind(){return Kind.DIRECT_CLOUD;}
}
