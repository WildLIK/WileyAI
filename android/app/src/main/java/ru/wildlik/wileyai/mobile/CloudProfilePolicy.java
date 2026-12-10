package ru.wildlik.wileyai.mobile;

/** Local rules shared by profile editing and send admission. */
final class CloudProfilePolicy {
    static final String LEGACY="legacy";

    static String credential(String previousEndpoint,String previousKey,String endpoint,String entered,boolean keyless){
        if(keyless)return "";
        if(!entered.isEmpty())return entered;
        if(previousEndpoint==null||previousKey.isEmpty())return "";
        if(previousEndpoint.equals(endpoint))return previousKey;
        throw new IllegalArgumentException("Для другого адреса введите его ключ или выберите «Без ключа».");
    }

    static String stamp(String profile,String revision){
        return profile.isEmpty()||revision.isEmpty()?profile:profile+":"+revision;
    }

    static boolean isCurrent(String expected,String actual,boolean cloud,boolean gateway,boolean account){
        return !expected.isEmpty()&&expected.equals(actual)&&cloud&&!gateway&&!account;
    }

    private CloudProfilePolicy(){}
}
