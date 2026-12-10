package ru.wildlik.wileyai.mobile;

import android.app.Activity;
import android.app.AlertDialog;
import android.content.Intent;
import android.net.Uri;
import android.text.InputFilter;
import android.text.InputType;
import android.view.View;
import android.widget.EditText;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.Switch;
import android.widget.TextView;
import android.widget.Toast;

/** Saving a direct API profile and authorizing its use are separate owner actions. */
final class CloudPanel {
    private final Activity activity;
    private final MobileUi ui;
    private final SettingsRepository settings;
    private TextView state;
    private Switch enabled;
    private LinearLayout profiles;

    CloudPanel(Activity activity,MobileUi ui){this.activity=activity;this.ui=ui;settings=new SettingsRepository(activity);}

    void render(LinearLayout parent){
        state=ui.text("",16,ui.theme.accentText);parent.addView(state);
        enabled=ui.setting(parent,"Облачный чат и голосовой разговор",false,on->{
            if(changingSwitch)return;
            if(on){
                showSwitch(false);
                try{
                    var selected=settings.cloudProfiles().stream().filter(SettingsRepository.CloudProfile::selected).findFirst();
                    if(selected.isPresent())confirm(selected.get());
                    else status("Выберите сохранённый профиль или добавьте подключение.");
                }catch(Exception invalid){status("Не удалось прочитать защищённые профили.");}
            }else{
                settings.preferences.edit().putBoolean("cloud_enabled",false).apply();
                refresh();
            }
        });
        profiles=ui.vertical();parent.addView(profiles);
        parent.addView(ui.button("Добавить подключение",this::addProfile));
        LinearLayout help=ui.disclosure(parent,"Сервисы и ключи");
        help.addView(ui.text("Используйте HTTPS-адрес совместимого Chat Completions API и ID модели. Логин от сайта нейросети не нужен. ChatGPT и Gateway настраиваются отдельно в разделе «Мозг».",14,ui.theme.secondary));
        ui.link(help,"Получить ключ Gemini","Доступность зависит от региона, аккаунта и модели",()->open("https://aistudio.google.com/apikey"));
        ui.link(help,"DeepSeek API","Документация и кабинет ключей",()->open("https://api-docs.deepseek.com/"));
        refresh();
    }

    private boolean changingSwitch;
    private void showSwitch(boolean value){changingSwitch=true;enabled.setChecked(value);changingSwitch=false;}

    private void addProfile(){
        ui.dialog().setTitle("Добавить профиль API").setItems(new String[]{"Свой HTTPS-адрес","Gemini","DeepSeek","OpenRouter","OpenAI"},
            (dialog,index)->{
                String[] endpoints={"","https://generativelanguage.googleapis.com/v1beta/openai/","https://api.deepseek.com/v1","https://openrouter.ai/api/v1","https://api.openai.com/v1"};
                String[] labels={"","Gemini","DeepSeek","OpenRouter","OpenAI"};
                configure(null,labels[index],endpoints[index]);
            }).setNegativeButton("Отмена",null).show();
    }

    private void confirm(SettingsRepository.CloudProfile profile){
        ui.dialog().setTitle("Использовать «"+profile.label()+"»?")
            .setMessage(profile.endpoint()+"\nМодель: "+profile.model()+"\n\nСервис получит новое сообщение. История чата, память, профиль и аудио не отправляются. Результаты инструментов требуют отдельного согласия.")
            .setNegativeButton("Отмена",null).setPositiveButton("Включить",(dialog,which)->{
                try{settings.enableCloudProfile(profile);refresh();}
                catch(Exception invalid){status("Профиль изменился или недоступен. Выберите его снова.");}
            }).show();
    }

    private void configure(SettingsRepository.CloudProfile profile,String initialLabel,String initialEndpoint){
        LinearLayout form=ui.vertical();ui.padded(form,12);
        EditText name=field("Название профиля",initialLabel,64),endpoint=field("HTTPS-адрес API",initialEndpoint,512);
        EditText model=field("ID модели",profile==null?"":profile.model(),160),key=field("Новый ключ для этого адреса", "",4096);
        key.setInputType(InputType.TYPE_CLASS_TEXT|InputType.TYPE_TEXT_VARIATION_PASSWORD);
        key.setSaveEnabled(false);
        key.setImportantForAutofill(View.IMPORTANT_FOR_AUTOFILL_NO);
        clearKeyWhenEndpointChanges(endpoint,key);
        form.addView(name);form.addView(endpoint);form.addView(model);form.addView(key);
        if(profile!=null&&profile.authenticated())
            form.addView(ui.text("Ключ сохранён. Пустое поле оставляет его только для прежнего HTTPS-адреса.",14,ui.theme.secondary));
        Switch keyless=ui.setting(form,"Без ключа",false,on->key.setEnabled(!on));
        form.addView(ui.button("Получить список моделей",()->catalog(profile,form,endpoint,model,key,keyless)));
        ScrollView scroll=new ScrollView(activity);scroll.addView(form);
        var builder=ui.dialog().setTitle(profile==null?"Новый профиль API":"Профиль API").setView(scroll)
            .setNegativeButton("Отмена",null).setPositiveButton("Сохранить",null);
        if(profile!=null)builder.setNeutralButton("Удалить",(dialog,which)->delete(profile));
        AlertDialog dialog=builder.show();
        dialog.setOnDismissListener(ignored->key.getText().clear());
        dialog.getButton(AlertDialog.BUTTON_POSITIVE).setOnClickListener(v->{
            try{
                settings.saveCloudProfile(profile,text(name),text(endpoint),text(model),text(key),keyless.isChecked());
                refresh();dialog.dismiss();
            }catch(IllegalArgumentException invalid){endpoint.setError(invalid.getMessage());}
            catch(Exception invalid){endpoint.setError("Проверьте HTTPS-адрес, ID модели и доступ к защищённым настройкам.");}
        });
    }

    private void delete(SettingsRepository.CloudProfile profile){
        ui.dialog().setTitle("Удалить профиль API?").setMessage(profile.label())
            .setNegativeButton("Отмена",null).setPositiveButton("Удалить",(dialog,which)->{
                try{settings.deleteCloudProfile(profile);refresh();}
                catch(Exception invalid){status("Не удалось удалить профиль. Откройте список заново.");}
            }).show();
    }

    private void catalog(SettingsRepository.CloudProfile profile,LinearLayout form,EditText endpoint,EditText model,EditText key,Switch keyless){
        String address=text(endpoint),entered=text(key);
        boolean noKey=keyless.isChecked();
        var worker=java.util.concurrent.Executors.newSingleThreadExecutor();
        worker.execute(()->{
            try{
                String credential=settings.cloudCatalogKey(profile,address,entered,noKey);
                var available=DirectModelCatalog.models(address,credential);
                String[] labels=new String[available.length()];
                for(int i=0;i<labels.length;i++)labels[i]=available.getJSONObject(i).getString("name");
                activity.runOnUiThread(()->{
                    if(activity.isDestroyed()||!form.isAttachedToWindow())return;
                    if(!address.equals(text(endpoint))||!entered.equals(text(key))||noKey!=keyless.isChecked()){
                        endpoint.setError("Настройка изменилась. Получите список заново.");return;
                    }
                    ui.dialog().setTitle("Модели сервиса").setItems(labels,(d,i)->model.setText(available.optJSONObject(i).optString("id")))
                        .setNegativeButton("Отмена",null).show();
                });
            }catch(Exception invalid){activity.runOnUiThread(()->{
                if(!activity.isDestroyed()&&form.isAttachedToWindow())endpoint.setError("Не удалось получить список моделей. Проверьте адрес и ключ или введите ID вручную.");
            });}finally{worker.shutdown();}
        });
    }

    static void clearKeyWhenEndpointChanges(EditText endpoint,EditText key){
        endpoint.addTextChangedListener(new android.text.TextWatcher(){
            public void beforeTextChanged(CharSequence value,int start,int count,int after){}
            public void onTextChanged(CharSequence value,int start,int before,int count){}
            public void afterTextChanged(android.text.Editable value){
                if(key.length()>0){
                    key.getText().clear();
                    key.setError("Адрес изменился. Введите ключ для нового адреса.");
                }
            }
        });
    }

    private EditText field(String hint,String value,int max){
        EditText field=ui.field(hint);field.setSingleLine(true);
        field.setFilters(new InputFilter[]{new InputFilter.LengthFilter(max)});field.setText(value);
        return field;
    }

    private static String text(EditText field){return field.getText().toString().trim();}

    private void refresh(){
        profiles.removeAllViews();
        try{
            var entries=settings.cloudProfiles();
            boolean active=CloudChat.enabled(activity);
            showSwitch(active);
            status(entries.stream().filter(SettingsRepository.CloudProfile::selected).findFirst()
                .map(profile->(active?"Включён · ":"Выбран · ")+profile.label()).orElse("Прямые API не выбраны"));
            for(var profile:entries)ui.link(profiles,profile.label(),profile.model()+" · "+profile.endpoint(),()->{
                ui.dialog().setTitle(profile.label()).setItems(new String[]{"Включить профиль","Настроить профиль","Резервные профили"},(d,i)->{
                    if(i==0)confirm(profile);else if(i==1)configure(profile,profile.label(),profile.endpoint());else reserves(profile);
                }).setNegativeButton("Закрыть",null).show();
            });
        }catch(Exception invalid){status("Сохранённые профили недоступны.");}
    }

    private void reserves(SettingsRepository.CloudProfile owner){
        try{
            var plan=settings.cloudReserves(owner);
            var options=new java.util.ArrayList<>(settings.cloudProfiles());
            options.removeIf(p->p.id().equals(owner.id()));
            String service=CloudProfileRoutes.group(owner.endpoint());
            options.sort(java.util.Comparator.comparing(p->!service.equals(CloudProfileRoutes.group(p.endpoint()))));
            if(options.isEmpty()){status("Сначала добавьте ещё один прямой профиль API.");return;}
            String[] labels=new String[options.size()];
            boolean[] chosen=new boolean[options.size()];
            for(int i=0;i<options.size();i++){
                var p=options.get(i);
                String group=CloudProfileRoutes.group(p.endpoint());
                labels[i]=(service.equals(group)?"Та же группа":"Другая группа")+" · "+group+"\n"+p.label()+" · "+p.model()+"\n"+p.endpoint();
                chosen[i]=plan.targets().stream().anyMatch(t->t.id().equals(p.id())&&t.revision().equals(p.revision()));
            }
            ui.dialog().setTitle("Резерв для «"+owner.label()+"»")
                .setMultiChoiceItems(labels,chosen,(dialog,index,on)->chosen[index]=on)
                .setNegativeButton("Отмена",null).setPositiveButton("Продолжить",(dialog,which)->{
                    var selected=new java.util.ArrayList<SettingsRepository.CloudProfile>();
                    for(int i=0;i<options.size();i++)if(chosen[i])selected.add(options.get(i));
                    String destinations=selected.stream().map(p->p.label()+" · "+p.model()+"\n"+p.endpoint())
                        .collect(java.util.stream.Collectors.joining("\n\n"));
                    String notice=selected.isEmpty()?"Резервные отправки для этого профиля будут выключены."
                        :"Этим профилям разрешается передать только текущий текстовый вопрос. При временной недоступности сначала проверяется та же группа, затем другие. До трёх отправок вместе с основной.\n\n"+destinations;
                    ui.dialog().setTitle("Разрешённые назначения").setMessage(notice).setNegativeButton("Отмена",null)
                        .setPositiveButton("Сохранить",(d,w)->{
                            try{settings.saveCloudReserves(owner,plan.grant(),selected);refresh();}
                            catch(Exception error){status("Не удалось сохранить разрешения. Откройте настройки заново.");}
                        }).show();
                }).show();
        }catch(Exception invalid){status("Не удалось прочитать резервные профили.");}
    }

    private void status(String message){state.setText(message);}
    private void open(String url){try{activity.startActivity(new Intent(Intent.ACTION_VIEW,Uri.parse(url)));}catch(Exception unavailable){Toast.makeText(activity,"Браузер не найден",Toast.LENGTH_SHORT).show();}}
}
