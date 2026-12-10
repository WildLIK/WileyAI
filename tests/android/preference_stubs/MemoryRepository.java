package ru.wildlik.wileyai.mobile;

import android.database.sqlite.SQLiteDatabase;

/** Storage insert boundary. Android instrumentation uses the real MemoryRepository. */
final class MemoryRepository {
    static void insert(SQLiteDatabase db,String id,String text,String scope,String category,String source,
                       String status,boolean pinned,long now,Long expiresAt){
        db.execSQL("INSERT INTO memory_items(id,text,scope,category,source,status,priority,created_at,updated_at,search_text,expires_at) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
            new Object[]{id,text,scope,category,source,status,pinned?1:0,now,now,text,expiresAt});
    }
}
