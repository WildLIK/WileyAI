package ru.wildlik.wileyai.mobile;

import android.app.Activity;
import android.text.InputFilter;
import android.text.InputType;
import android.widget.Button;
import android.widget.EditText;
import android.widget.LinearLayout;
import android.widget.Toast;

final class PersonalPanel {
    private static final String[] MEMORY_CATEGORIES={"fact","preference","project","person_relation","event"};
    private static final String[] MEMORY_CATEGORY_LABELS={"Факт","Предпочтение","Проект","Человек и связь","Событие"};
    private static final int MEMORY_PAGE_SIZE=30;
    private final Activity activity;
    private final MobileUi ui;
    private final PersonalPreferences preferences;

    PersonalPanel(Activity activity,MobileUi ui){
        this.activity=activity;
        this.ui=ui;
        preferences=new PersonalPreferences(activity);
    }

    void profile(LinearLayout parent){
        EditText name=input(parent,"Ваше имя",preferences.name(),80,false);
        EditText address=input(parent,"Как к вам обращаться",preferences.address(),80,false);
        EditText general=input(parent,"Основные предпочтения",preferences.preferences(),350,true);
        parent.addView(ui.button("Сохранить профиль",()->{
            preferences.profile(name.getText().toString(),address.getText().toString(),general.getText().toString());
            saved();
        }));
        localOnly(parent);
    }

    void communication(LinearLayout parent){
        EditText instructions=input(parent,"Например, отвечай кратко и на «ты»",preferences.instructions(),600,true);
        var enabled=ui.setting(parent,"Учитывать пожелания о стиле",preferences.instructionsEnabled(),
            on->preferences.communication(preferences.instructions(),on));
        parent.addView(ui.button("Сохранить инструкции",()->{
            preferences.communication(instructions.getText().toString(),enabled.isChecked());
            saved();
        }));
        localOnly(parent);
    }

    private void localOnly(LinearLayout parent){
        parent.addView(ui.text("Используется в текстовых ответах локальной модели. Данные хранятся на телефоне.",14,ui.theme.secondary));
    }

    void memory(LinearLayout parent){
        new MemoryView(parent).load(0);
    }

    private final class MemoryView {
        private final LinearLayout parent,records;
        private final EditText search;
        private final Button categoryButton;
        private int category=-1;
        private int request;
        private boolean showArchive;
        private Button syncButton;

        MemoryView(LinearLayout parent){
            this.parent=parent;
            ui.setting(parent,"Учитывать воспоминания в локальных ответах",preferences.memoryEnabled(),preferences::memoryEnabled);
            LinearLayout learning=ui.disclosure(parent,"Предпочтения из локальных чатов");
            learning.addView(ui.text("В новых текстовых чатах на телефоне Уайли может заметить фразы вроде «Я предпочитаю короткие ответы». Предложения действуют 7 дней. В автоматическом режиме нужны два разных чата и два дня по UTC. Смена режима очищает ожидающие предложения.",14,ui.theme.secondary));
            loadLearning(learning);
            LinearLayout actions=ui.row();
            actions.addView(ui.button("Добавить",()->editMemory(null,this)),new LinearLayout.LayoutParams(0,-2,1));
            categoryButton=ui.button("Все категории",this::chooseCategory);
            actions.addView(categoryButton,new LinearLayout.LayoutParams(0,-2,1));
            parent.addView(actions);
            search=ui.field("Поиск воспоминаний");
            search.setSingleLine(true);
            search.setImeOptions(android.view.inputmethod.EditorInfo.IME_ACTION_SEARCH);
            search.setOnEditorActionListener((label,action,event)->{
                if(action!=android.view.inputmethod.EditorInfo.IME_ACTION_SEARCH)return false;
                load(0);return true;
            });
            LinearLayout searchRow=ui.row();
            searchRow.addView(search,new LinearLayout.LayoutParams(0,-2,1));
            searchRow.addView(ui.button("Найти",()->load(0)));
            parent.addView(searchRow);
            ui.setting(parent,"Показать архив и истёкшие записи",false,on->{showArchive=on;load(0);});
            if(activity instanceof MainActivity main){
                LinearLayout transfer=ui.disclosure(parent,"Перенос памяти");
                transfer.addView(ui.button("Экспорт активных записей",()->main.exportMemory(category<0?"":MEMORY_CATEGORIES[category])));
                transfer.addView(ui.button("Импорт из файла",main::chooseMemoryImport));
                syncButton=ui.button("Обмен с сопряжённым ПК",this::chooseExchange);
                transfer.addView(syncButton);
            }
            records=ui.vertical();
            parent.addView(records);
        }

        private void chooseExchange(){
            String[] options={"Факты","Предпочтения"};
            ui.dialog().setTitle("Какую категорию передать ПК?").setItems(options,(dialog,index)->{
                String category=index==0?"fact":"preference";
                String[] modes={"Обменяться изменениями","Принять версии ПК для спорных записей","Начать после нового разрешения на ПК"};
                ui.dialog().setTitle(options[index]).setItems(modes,(choice,mode)->{
                    ui.dialog().setTitle(modes[mode])
                        .setMessage("Выбранные личные записи будут переданы сопряжённому ПК. Изменения и удаления передаются в обе стороны."
                            +(mode==1?" В спорных записях текущий текст будет заменён версией компьютера.":""))
                        .setNegativeButton("Отмена",null).setPositiveButton("Продолжить",(ok,which)->{
                            syncButton.setEnabled(false);
                            syncButton.setText("Обмениваюсь с ПК…");
                            new Thread(()->{
                                String message;
                                try{message=MemoryPeerSync.run(activity,category,mode==1,mode==2);}
                                catch(Exception error){message=error instanceof PcGateway.ApiException || error instanceof IllegalStateException
                                    ? error.getMessage():"Не удалось завершить обмен. Проверьте подключение и разрешение на ПК.";}
                                String result=message;
                                activity.runOnUiThread(()->{
                                    syncButton.setEnabled(true);
                                    syncButton.setText("Обмен с сопряжённым ПК");
                                    if(!visible())return;
                                    ui.dialog().setTitle("Обмен памятью").setMessage(result).setPositiveButton("Закрыть",null).show();
                                    load(0);
                                });
                            },"WileyAI-memory-exchange").start();
                        }).show();
                }).show();
            }).show();
        }

        private void chooseCategory(){
            String[] options=new String[MEMORY_CATEGORY_LABELS.length+1];
            options[0]="Все категории";
            System.arraycopy(MEMORY_CATEGORY_LABELS,0,options,1,MEMORY_CATEGORY_LABELS.length);
            ui.dialog().setTitle("Категория памяти").setSingleChoiceItems(options,category+1,(dialog,selected)->{
                category=selected-1;
                categoryButton.setText(options[selected]);
                dialog.dismiss();load(0);
            }).setNegativeButton("Закрыть",null).show();
        }

        void load(int offset){
            int current=++request;
            String filter=category<0?"":MEMORY_CATEGORIES[category],query=search.getText().toString().trim();
            boolean archive=showArchive;
            if(offset==0)records.removeAllViews();
            var status=ui.text("Ищу воспоминания…",14,ui.theme.secondary);
            records.addView(status);
            PersonalPreferences.useMemory(()->query.isBlank()
                ?preferences.memories(filter,archive,MEMORY_PAGE_SIZE+1,offset)
                :preferences.searchMemories(query,filter,archive,MEMORY_PAGE_SIZE+1),entries->{
                if(activity.isDestroyed()||current!=request)return;
                records.removeView(status);
                if(entries.isEmpty()){records.addView(ui.text("Подходящих записей нет.",14,ui.theme.secondary));return;}
                for(int i=0;i<Math.min(entries.size(),MEMORY_PAGE_SIZE);i++){
                    var entry=entries.get(i);
                    String label=entry.text().replaceAll("\\s+"," ");
                    if(label.length()>112)label=label.substring(0,112)+"…";
                    var name=ui.link(records,label,summary(entry),()->editMemory(entry,this));
                    name.setMaxLines(2);
                }
                if(entries.size()>MEMORY_PAGE_SIZE){
                    if(query.isBlank()){
                        Button more=ui.button("Показать ещё",()->load(offset+MEMORY_PAGE_SIZE));
                        more.setOnClickListener(v->{records.removeView(more);load(offset+MEMORY_PAGE_SIZE);});
                        records.addView(more);
                    }else records.addView(ui.text("Показаны первые 30 записей. Уточните запрос.",14,ui.theme.secondary));
                }
            },failure->{if(!activity.isDestroyed()&&current==request)status.setText(failure);});
        }

        boolean visible(){return !activity.isDestroyed()&&!activity.isFinishing()&&parent.isAttachedToWindow();}

        private void loadLearning(LinearLayout section){
            String[] modes={"Выключено","Спрашивать перед сохранением","Сохранять после двух подтверждений"};
            Button choose=ui.button("Загрузка настроек…",()->{});
            choose.setEnabled(false);section.addView(choose);
            LinearLayout pending=ui.vertical();section.addView(pending);
            Runnable[] refresh=new Runnable[1];
            refresh[0]=()->PersonalPreferences.useMemory(preferences::learning,state->{
                if(!visible())return;
                choose.setText(modes[state.mode()]);choose.setEnabled(true);
                choose.setOnClickListener(v->ui.dialog().setTitle("Предпочтения из новых чатов")
                    .setSingleChoiceItems(modes,state.mode(),(dialog,index)->{
                        dialog.dismiss();choose.setEnabled(false);
                        PersonalPreferences.useMemory(()->{preferences.learningMode(index);return true;},unused->refresh[0].run(),
                            failure->{choose.setEnabled(true);toast(failure);});
                    }).setNegativeButton("Отмена",null).show());
                pending.removeAllViews();
                for(var candidate:state.candidates()){
                    ui.link(pending,candidate.choice().text,"Сообщений с таким предпочтением: "+candidate.observations(),()->
                        ui.dialog().setTitle("Сохранить предпочтение?").setMessage(candidate.choice().text+
                            (candidate.conflict()?"\n\nЕсть другой вариант для того же свойства. Сохранение добавит эту запись. Другой вариант можно отклонить или убрать в архив.":""))
                            .setPositiveButton("Сохранить",(d,w)->review(candidate,true,refresh[0]))
                            .setNegativeButton("Отклонить",(d,w)->review(candidate,false,refresh[0]))
                            .setNeutralButton("Позже",null).show());
                }
            },failure->{if(visible())choose.setText(failure);});
            refresh[0].run();
        }

        private void review(PreferenceLearning.Candidate candidate,boolean accept,Runnable refresh){
            PersonalPreferences.useMemory(()->{preferences.reviewPreference(candidate,accept);return true;},unused->{
                if(visible()){refresh.run();load(0);}
            },failure->{if(visible()){toast(failure);refresh.run();}});
        }
    }

    private static int categoryIndex(String category){
        for(int i=0;i<MEMORY_CATEGORIES.length;i++)if(MEMORY_CATEGORIES[i].equals(category))return i;
        return 0;
    }

    private String summary(PersonalPreferences.Memory entry){
        String state=entry.status().equals("archived")?"Архив":entry.status().equals("disputed")?"Противоречие"
            :entry.expiresAt()!=null&&entry.expiresAt()<=System.currentTimeMillis()?"Истекло":entry.pinned()?"Закреплено":"Актуально";
        String origin=switch(entry.source()){
            case "auto_preference" -> "Из двух локальных чатов";
            case "reviewed_preference" -> "Предложение подтверждено";
            case "legacy" -> "Перенесено";
            case "import" -> "Из пакета";
            default -> "Запись владельца";
        };
        return MEMORY_CATEGORY_LABELS[categoryIndex(entry.category())]+" · "+state+" · "+origin
            +(entry.updatedAt()>0?" · "+android.text.format.DateFormat.getDateFormat(activity).format(new java.util.Date(entry.updatedAt())):"");
    }

    private void history(PersonalPreferences.Memory entry,MemoryView view){
        PersonalPreferences.useMemory(()->preferences.memoryHistory(entry.id()),versions->{
            if(!view.visible())return;
            StringBuilder contents=new StringBuilder();
            for(var version:versions){
                if(contents.length()>4000)break;
                contents.append("Редакция ").append(version.number()).append('\n').append(version.text()).append("\n\n");
            }
            ui.dialog().setTitle("История изменений").setMessage(contents.length()==0?"Предыдущих редакций нет.":contents.toString())
                .setPositiveButton("Закрыть",null).show();
        },failure->{if(view.visible())toast(failure);});
    }

    private void editMemory(PersonalPreferences.Memory entry,MemoryView view){
        LinearLayout form=ui.vertical();
        ui.padded(form,8);
        EditText editor=input(form,"Подтверждённый факт или предпочтение",entry==null?"":entry.text(),800,true);
        int[] category={entry==null?0:categoryIndex(entry.category())};
        Button choose=ui.button(MEMORY_CATEGORY_LABELS[category[0]],()->{});
        choose.setOnClickListener(v->ui.dialog().setTitle("Категория записи")
            .setSingleChoiceItems(MEMORY_CATEGORY_LABELS,category[0],(dialog,index)->{
                category[0]=index;choose.setText(MEMORY_CATEGORY_LABELS[index]);dialog.dismiss();
            }).setNegativeButton("Закрыть",null).show());
        form.addView(choose);
        var pinned=ui.setting(form,"Закрепить",entry!=null&&entry.pinned(),on->{});
        var archived=ui.setting(form,"Убрать в архив",entry!=null&&entry.status().equals("archived"),on->{});
        if(entry!=null&&entry.revision()>1)form.addView(ui.button("История изменений",()->history(entry,view)));
        var builder=ui.dialog().setTitle(entry==null?"Новое воспоминание":"Воспоминание").setView(form)
            .setNegativeButton("Отмена",null).setPositiveButton("Сохранить",null);
        if(entry!=null)builder.setNeutralButton("Удалить",(d,w)->ui.dialog().setTitle("Удалить воспоминание?")
            .setMessage("Запись, её редакции и поисковые данные будут удалены с телефона.")
            .setNegativeButton("Отмена",null).setPositiveButton("Удалить",(confirm,which)->
                PersonalPreferences.useMemory(()->{preferences.removeMemory(entry);return true;},unused->{if(view.visible())view.load(0);},
                    failure->{if(view.visible())toast(failure);})).show());
        android.widget.ScrollView scroll=new android.widget.ScrollView(activity);
        scroll.addView(form);
        builder.setView(scroll);
        var dialog=builder.show();
        dialog.getButton(android.app.AlertDialog.BUTTON_POSITIVE).setOnClickListener(v->{
            String value=editor.getText().toString().trim();
            if(value.isEmpty()){editor.setError("Введите текст");return;}
            v.setEnabled(false);
            boolean fix=pinned.isChecked(),archive=archived.isChecked();
            String selected=MEMORY_CATEGORIES[category[0]];
            PersonalPreferences.useMemory(()->{
                preferences.saveMemory(entry,value,selected,"manual",fix,archive);return true;
            },unused->{if(view.visible()){dialog.dismiss();view.load(0);}},failure->{
                if(view.visible()&&dialog.isShowing()){editor.setError(failure);v.setEnabled(true);}
            });
        });
    }

    private void toast(String message){Toast.makeText(activity,message,Toast.LENGTH_LONG).show();}

    private EditText input(LinearLayout parent,String label,String value,int max,boolean multiline){
        var caption=ui.text(label,14,ui.theme.secondary);
        caption.setPadding(ui.dp(4),ui.dp(10),0,ui.dp(4));
        parent.addView(caption);
        EditText field=ui.field(label);
        field.setFilters(new InputFilter[]{new InputFilter.LengthFilter(max)});
        if(multiline){
            field.setInputType(InputType.TYPE_CLASS_TEXT|InputType.TYPE_TEXT_FLAG_MULTI_LINE|InputType.TYPE_TEXT_FLAG_CAP_SENTENCES);
            field.setMinLines(2);
        }else field.setSingleLine(true);
        field.setText(value);
        parent.addView(field);
        return field;
    }

    private void saved(){android.widget.Toast.makeText(activity,"Сохранено",android.widget.Toast.LENGTH_SHORT).show();}

}
