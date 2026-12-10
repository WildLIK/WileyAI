package ru.wildlik.wileyai.mobile;

import java.net.URI;
import java.util.ArrayList;
import java.util.Comparator;
import java.util.HashSet;
import java.util.List;
import java.util.Locale;
import org.json.JSONArray;
import org.json.JSONObject;

/** Grants name exact profile revisions. Service groups are the HTTPS authority of the endpoint. */
final class CloudProfileRoutes {
    record Target(String id,String revision,String label,String endpoint){
        String stamp(){return CloudProfilePolicy.stamp(id,revision);}
    }
    record Plan(String primary,String grant,List<Target> targets){}
    interface Access {
        Plan plan(String selection)throws Exception;
        JSONObject resolve(Plan plan,Target target)throws Exception;
    }

    static String group(String endpoint){
        URI uri=URI.create(endpoint);
        return uri.getHost().toLowerCase(Locale.ROOT)+(uri.getPort()>0&&uri.getPort()!=443?":"+uri.getPort():"");
    }

    static Target target(JSONObject entry)throws Exception{
        return new Target(entry.getString("id"),entry.getString("revision"),entry.getString("label"),entry.getString("endpoint"));
    }

    static Plan plan(JSONObject primary,JSONArray entries)throws Exception{
        Target first=target(primary);
        List<Target> targets=new ArrayList<>(List.of(first));
        JSONObject policy=primary.optJSONObject("fallback");
        String grant="";
        if(policy!=null){
            grant=policy.getString("revision");
            if(grant.isBlank())throw new IllegalStateException("Нет версии согласия на резерв.");
            JSONArray allowed=policy.getJSONArray("profiles");
            if(allowed.length()>12)throw new IllegalStateException("Слишком много резервных профилей.");
            var seen=new HashSet<String>();
            seen.add(first.id());
            for(int i=0;i<allowed.length();i++){
                JSONObject consent=allowed.getJSONObject(i);
                String id=consent.getString("id"),revision=consent.getString("revision");
                if(!seen.add(id))throw new IllegalStateException("Резервный профиль указан повторно.");
                for(int j=0;j<entries.length();j++){
                    Target candidate=target(entries.getJSONObject(j));
                    if(id.equals(candidate.id())&&revision.equals(candidate.revision()))targets.add(candidate);
                }
            }
            targets.subList(1,targets.size()).sort(Comparator.comparing(t->!group(t.endpoint()).equals(group(first.endpoint()))));
        }
        return new Plan(first.stamp(),grant,List.copyOf(targets));
    }

    static JSONObject resolve(Plan expected,Target target,JSONObject primary,JSONArray entries)throws Exception{
        var current=plan(primary,entries);
        if(!expected.primary().equals(current.primary())||!current.grant().equals(expected.grant())
                ||!expected.targets().contains(target)||!current.targets().contains(target))
            throw new IllegalStateException("Разрешение на адрес изменилось. Отправьте запрос заново.");
        for(int i=0;i<entries.length();i++){
            var entry=entries.getJSONObject(i);
            if(target.id().equals(entry.getString("id")))return entry;
        }
        throw new IllegalStateException("Профиль больше не доступен.");
    }

    private CloudProfileRoutes(){}
}
