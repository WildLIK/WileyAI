package ru.wildlik.wileyai.mobile;

import android.database.sqlite.SQLiteDatabase;

final class PreferenceSqliteHost {
    public static void main(String[] args)throws Exception{
        try(var db=new SQLiteDatabase(args[0])){
            PreferenceLearning.create(db);
            PreferenceLearningProbe.run(db);
        }
    }
}
