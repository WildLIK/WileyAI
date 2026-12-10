package ru.wildlik.wileyai.mobile;

import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.nio.ByteBuffer;
import java.nio.charset.StandardCharsets;
import java.security.GeneralSecurityException;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.Base64;
import java.util.HashSet;
import java.util.List;
import java.util.Set;
import java.util.UUID;
import org.json.JSONArray;
import org.json.JSONException;
import org.json.JSONObject;
import org.json.JSONTokener;

/** Validates the portable v1 JSON manifest on both sides of the encrypted envelope. */
final class MemoryTransfer {
    static final int MAX_ENTRIES=1000;
    private static final String FORMAT="wileyai-memory";
    private static final long MAX_TIME=253_402_300_799_999L;
    private static final Set<String> CATEGORIES=Set.of("fact","preference","project","event","person_relation");
    record Fact(String id,String text,String category,long createdAt,long updatedAt,int priority) {}
    record Package(List<Fact> records,List<String> deleted) {
        Package { records=List.copyOf(records);deleted=List.copyOf(deleted); }
    }

    static byte[] encrypt(Package snapshot,char[] password) throws GeneralSecurityException,JSONException {
        validate(snapshot);
        JSONArray records=new JSONArray();
        for(Fact fact:snapshot.records())records.put(new JSONObject().put("id",fact.id()).put("text",fact.text())
            .put("category",fact.category()).put("created_at",fact.createdAt()).put("updated_at",fact.updatedAt()).put("priority",fact.priority()));
        byte[] content=new JSONObject().put("records",records).put("deleted",new JSONArray(snapshot.deleted()))
            .toString().getBytes(StandardCharsets.UTF_8);
        try{
            var sealed=MemoryTransferCrypto.seal(password,content);
            Base64.Encoder encoding=Base64.getEncoder();
            byte[] result=new JSONObject().put("format",FORMAT).put("version",1)
                .put("salt",encoding.encodeToString(sealed.salt())).put("nonce",encoding.encodeToString(sealed.nonce()))
                .put("ciphertext",encoding.encodeToString(sealed.ciphertext())).toString().getBytes(StandardCharsets.UTF_8);
            if(result.length>MemoryTransferCrypto.MAX_FILE_BYTES)throw invalidFormat();
            return result;
        }finally{Arrays.fill(content,(byte)0);}
    }

    static Package decrypt(byte[] binary,char[] password) throws GeneralSecurityException {
        if(binary.length==0||binary.length>MemoryTransferCrypto.MAX_FILE_BYTES)throw invalidFormat();
        byte[] plain=null;
        try{
            JSONObject envelope=parse(binary);
            if(envelope.length()!=5||!FORMAT.equals(string(envelope.get("format")))||integer(envelope.get("version"))!=1)throw invalidFormat();
            byte[] salt=base64(envelope.get("salt")),nonce=base64(envelope.get("nonce")),cipher=base64(envelope.get("ciphertext"));
            plain=MemoryTransferCrypto.open(password,new MemoryTransferCrypto.Sealed(salt,nonce,cipher));
            JSONObject contents=parse(plain);
            if(contents.length()!=2)throw invalidFormat();
            JSONArray records=contents.getJSONArray("records"),deleted=contents.getJSONArray("deleted");
            if((long)records.length()+deleted.length()>MAX_ENTRIES)throw invalidFormat();
            List<Fact> facts=new ArrayList<>(records.length());
            List<String> tombstones=new ArrayList<>(deleted.length());
            for(int i=0;i<records.length();i++){
                JSONObject entry=records.getJSONObject(i);
                if(entry.length()!=6)throw invalidFormat();
                long priority=integer(entry.get("priority"));
                if(priority!=0&&priority!=1)throw invalidFormat();
                facts.add(new Fact(string(entry.get("id")),string(entry.get("text")),string(entry.get("category")),
                    integer(entry.get("created_at")),integer(entry.get("updated_at")),(int)priority));
            }
            for(int i=0;i<deleted.length();i++)tombstones.add(string(deleted.get(i)));
            Package snapshot=new Package(facts,tombstones);
            validate(snapshot);
            return snapshot;
        }catch(JSONException|java.nio.charset.CharacterCodingException invalid){throw invalidFormat();}
        finally{if(plain!=null)Arrays.fill(plain,(byte)0);}
    }

    static byte[] read(InputStream source) throws IOException {
        ByteArrayOutputStream data=new ByteArrayOutputStream();
        byte[] chunk=new byte[8192];
        int size;
        while((size=source.read(chunk))!=-1){
            if(size>MemoryTransferCrypto.MAX_FILE_BYTES-data.size())throw new IOException("Package limit");
            data.write(chunk,0,size);
        }
        return data.toByteArray();
    }

    private static JSONObject parse(byte[] value) throws JSONException,java.nio.charset.CharacterCodingException {
        String text=StandardCharsets.UTF_8.newDecoder().decode(ByteBuffer.wrap(value)).toString();
        JSONTokener json=new JSONTokener(text);
        Object parsed=json.nextValue();
        if(!(parsed instanceof JSONObject object)||json.nextClean()!='\0')throw invalidFormat();
        return object;
    }

    static void validate(Package snapshot){
        if((long)snapshot.records().size()+snapshot.deleted().size()>MAX_ENTRIES)throw invalidFormat();
        Set<String> ids=new HashSet<>();
        for(Fact fact:snapshot.records()){
            if(!uuid(fact.id())||!ids.add(fact.id())||!CATEGORIES.contains(fact.category())||fact.text().isBlank()
                ||fact.text().codePointCount(0,fact.text().length())>400||!validUnicode(fact.text())
                ||!MemoryRetriever.safeToRemember(fact.text())||fact.createdAt()<0||fact.updatedAt()<fact.createdAt()
                ||fact.updatedAt()>MAX_TIME||(fact.priority()!=0&&fact.priority()!=1))throw invalidFormat();
        }
        for(String id:snapshot.deleted())if(!uuid(id)||!ids.add(id))throw invalidFormat();
    }

    private static boolean validUnicode(String value){
        return value.codePoints().noneMatch(character->character<=0x1f&&character!='\n'&&character!='\r'&&character!='\t'
            ||character>=0xd800&&character<=0xdfff);
    }

    private static String string(Object value){if(value instanceof String string)return string;throw invalidFormat();}
    private static long integer(Object value){if(value instanceof Integer||value instanceof Long)return ((Number)value).longValue();throw invalidFormat();}
    private static byte[] base64(Object value){
        String encoded=string(value);
        try{
            byte[] result=Base64.getDecoder().decode(encoded);
            if(!Base64.getEncoder().encodeToString(result).equals(encoded))throw invalidFormat();
            return result;
        }catch(IllegalArgumentException invalid){throw invalidFormat();}
    }

    private static boolean uuid(String value){
        try{return UUID.fromString(value).toString().equals(value);}
        catch(IllegalArgumentException invalid){return false;}
    }

    private static IllegalArgumentException invalidFormat(){return new IllegalArgumentException("Некорректный формат или содержимое пакета памяти.");}
    private MemoryTransfer(){}
}
