package ru.wildlik.wileyai.mobile;

import android.database.sqlite.SQLiteDatabase;
import android.database.sqlite.SQLiteException;

/** Local memory is stored alongside, independently of, phone chat history. */
final class MemorySchema {
    static final String MARKERS = "CREATE TABLE memory_migration (name TEXT PRIMARY KEY NOT NULL)";
    static final String ITEMS = "CREATE TABLE memory_items (rowid INTEGER PRIMARY KEY, id TEXT UNIQUE NOT NULL, scope TEXT NOT NULL, category TEXT NOT NULL CHECK(category IN ('fact','preference','project','person_relation','event')), source TEXT NOT NULL, text TEXT NOT NULL CHECK(length(text) BETWEEN 1 AND 400), search_text TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'active' CHECK(status IN ('active','archived','disputed')), revision INTEGER NOT NULL DEFAULT 1 CHECK(revision > 0), priority INTEGER NOT NULL DEFAULT 0 CHECK(priority IN (0,1)), visibility TEXT NOT NULL DEFAULT 'local_only' CHECK(visibility='local_only'), created_at INTEGER NOT NULL, updated_at INTEGER NOT NULL, expires_at INTEGER)";
    static final String SCOPE_INDEX = "CREATE INDEX memory_active_scope ON memory_items(scope,status,category,priority DESC,updated_at DESC)";
    static final String REVISIONS = "CREATE TABLE memory_revisions (memory_id TEXT NOT NULL REFERENCES memory_items(id) ON DELETE CASCADE, revision INTEGER NOT NULL, text TEXT NOT NULL, category TEXT NOT NULL, status TEXT NOT NULL, priority INTEGER NOT NULL, expires_at INTEGER, changed_at INTEGER NOT NULL, PRIMARY KEY(memory_id,revision))";
    static final String TOMBSTONES = "CREATE TABLE memory_tombstones (memory_id TEXT PRIMARY KEY NOT NULL, scope TEXT NOT NULL DEFAULT 'personal', category TEXT, deleted_at INTEGER NOT NULL)";
    static final String BLOCK_REUSE = "CREATE TRIGGER memory_block_reuse BEFORE INSERT ON memory_items WHEN EXISTS (SELECT 1 FROM memory_tombstones WHERE memory_id=new.id) BEGIN SELECT RAISE(ABORT,'memory_tombstoned'); END";
    static final String FTS = "CREATE VIRTUAL TABLE memory_fts USING fts4(search_text, tokenize=unicode61, prefix='3,4,5')";
    static final String FTS_INSERT = "CREATE TRIGGER memory_fts_insert AFTER INSERT ON memory_items BEGIN INSERT INTO memory_fts(docid,search_text) VALUES(new.rowid,new.search_text); END";
    static final String FTS_UPDATE = "CREATE TRIGGER memory_fts_update AFTER UPDATE OF search_text ON memory_items BEGIN DELETE FROM memory_fts WHERE docid=old.rowid; INSERT INTO memory_fts(docid,search_text) VALUES(new.rowid,new.search_text); END";
    static final String FTS_DELETE = "CREATE TRIGGER memory_fts_delete BEFORE DELETE ON memory_items BEGIN DELETE FROM memory_fts WHERE docid=old.rowid; END";

    static void create(SQLiteDatabase db){
        db.execSQL(MARKERS);
        db.execSQL(ITEMS);
        db.execSQL(SCOPE_INDEX);
        db.execSQL(REVISIONS);
        db.execSQL(TOMBSTONES);
        db.execSQL(BLOCK_REUSE);
        try {
            db.execSQL(FTS);
        } catch (SQLiteException failure) {
            String message=failure.getMessage();
            if(message!=null&&(message.contains("no such module: fts4")||message.contains("unknown tokenizer")||message.contains("no such tokenizer")))return;
            throw failure;
        }
        db.execSQL(FTS_INSERT);
        db.execSQL(FTS_UPDATE);
        db.execSQL(FTS_DELETE);
    }

    private MemorySchema(){}
}
