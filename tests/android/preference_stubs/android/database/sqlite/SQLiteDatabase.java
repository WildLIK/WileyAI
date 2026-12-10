package android.database.sqlite;

import android.database.Cursor;
import java.sql.*;

/** Tiny Android API adapter to real SQLite. The production learning rules run unchanged. */
public final class SQLiteDatabase implements AutoCloseable {
    private final Connection db;
    private boolean success;
    public SQLiteDatabase(String path) throws SQLException {
        db=DriverManager.getConnection("jdbc:sqlite:"+path);
        execSQL("PRAGMA foreign_keys=ON");
    }
    private PreparedStatement prepare(String sql,Object[] args) throws SQLException{
        var statement=db.prepareStatement(sql);
        if(args!=null)for(int i=0;i<args.length;i++)statement.setObject(i+1,args[i]);
        return statement;
    }
    public Cursor rawQuery(String sql,String[] args){
        try{return new Cursor(prepare(sql,args));}catch(SQLException e){throw new AssertionError(e);}
    }
    public void execSQL(String sql){execSQL(sql,null);}
    public void execSQL(String sql,Object[] args){
        try(var statement=prepare(sql,args)){statement.execute();}catch(SQLException e){throw new AssertionError(e);}
    }
    public void delete(String table,String filter,String[] args){
        execSQL("DELETE FROM "+table+(filter==null?"":" WHERE "+filter),args);
    }
    public void beginTransaction(){try{db.setAutoCommit(false);success=false;}catch(SQLException e){throw new AssertionError(e);}}
    public void setTransactionSuccessful(){success=true;}
    public void endTransaction(){
        try{if(success)db.commit();else db.rollback();db.setAutoCommit(true);}catch(SQLException e){throw new AssertionError(e);}
    }
    public void close() throws SQLException {db.close();}
}
