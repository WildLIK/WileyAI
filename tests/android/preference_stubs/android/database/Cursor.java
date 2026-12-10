package android.database;

import java.sql.*;

public final class Cursor implements AutoCloseable {
    private final PreparedStatement statement;
    private final ResultSet rows;
    public Cursor(PreparedStatement statement) throws SQLException {
        this.statement=statement;
        rows=statement.executeQuery();
    }
    public boolean moveToFirst(){return moveToNext();}
    public boolean moveToNext(){try{return rows.next();}catch(SQLException e){throw new AssertionError(e);}}
    public int getInt(int column){return (int)getLong(column);}
    public long getLong(int column){try{return rows.getLong(column+1);}catch(SQLException e){throw new AssertionError(e);}}
    public String getString(int column){try{return rows.getString(column+1);}catch(SQLException e){throw new AssertionError(e);}}
    public void close(){try{statement.close();}catch(SQLException e){throw new AssertionError(e);}}
}
