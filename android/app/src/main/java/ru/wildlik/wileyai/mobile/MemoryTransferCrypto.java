package ru.wildlik.wileyai.mobile;

import java.nio.CharBuffer;
import java.nio.charset.StandardCharsets;
import java.security.GeneralSecurityException;
import java.security.SecureRandom;
import java.text.Normalizer;
import java.util.Arrays;
import javax.crypto.Cipher;
import javax.crypto.SecretKeyFactory;
import javax.crypto.spec.GCMParameterSpec;
import javax.crypto.spec.PBEKeySpec;
import javax.crypto.spec.SecretKeySpec;

/** Cryptographic part of portable memory v1, shared with the host/JVM vector test. */
final class MemoryTransferCrypto {
    static final int MAX_FILE_BYTES=4*1024*1024;
    private static final int MAX_PLAINTEXT_BYTES=3*(MAX_FILE_BYTES-512)/4;
    private static final int ITERATIONS=600_000;
    private static final byte[] AAD="wileyai-memory:1".getBytes(StandardCharsets.US_ASCII);
    record Sealed(byte[] salt,byte[] nonce,byte[] ciphertext) {}

    static Sealed seal(char[] password,byte[] plaintext) throws GeneralSecurityException {
        SecureRandom random=new SecureRandom();
        byte[] salt=new byte[16],nonce=new byte[12];
        random.nextBytes(salt);random.nextBytes(nonce);
        return seal(password,plaintext,salt,nonce);
    }

    static Sealed seal(char[] password,byte[] plaintext,byte[] salt,byte[] nonce) throws GeneralSecurityException {
        if(plaintext.length==0||plaintext.length>MAX_PLAINTEXT_BYTES)throw new IllegalArgumentException("Размер пакета превышает предел формата.");
        return new Sealed(salt,nonce,cipher(Cipher.ENCRYPT_MODE,password,salt,nonce).doFinal(plaintext));
    }

    static byte[] open(char[] password,Sealed sealed) throws GeneralSecurityException {
        if(sealed.ciphertext().length<=16||sealed.ciphertext().length>MAX_PLAINTEXT_BYTES+16)
            throw new IllegalArgumentException("Размер пакета превышает предел формата.");
        return cipher(Cipher.DECRYPT_MODE,password,sealed.salt(),sealed.nonce()).doFinal(sealed.ciphertext());
    }

    private static Cipher cipher(int operation,char[] password,byte[] salt,byte[] nonce) throws GeneralSecurityException {
        if(salt.length!=16||nonce.length!=12)throw new IllegalArgumentException("Неверные параметры пакета памяти.");
        char[] normalized=Normalizer.normalize(CharBuffer.wrap(password),Normalizer.Form.NFKC).toCharArray();
        PBEKeySpec spec=null;
        byte[] key=null;
        try{
            if(Character.codePointCount(normalized,0,normalized.length)<8)
                throw new IllegalArgumentException("Пароль должен содержать не менее 8 символов.");
            var utf8=StandardCharsets.UTF_8.newEncoder().encode(CharBuffer.wrap(normalized));
            if(utf8.remaining()>1024)throw new IllegalArgumentException("Пароль слишком длинный.");
            if(utf8.hasArray())Arrays.fill(utf8.array(),(byte)0);
            spec=new PBEKeySpec(normalized,salt,ITERATIONS,256);
            key=SecretKeyFactory.getInstance("PBKDF2WithHmacSHA256").generateSecret(spec).getEncoded();
            Cipher cipher=Cipher.getInstance("AES/GCM/NoPadding");
            cipher.init(operation,new SecretKeySpec(key,"AES"),new GCMParameterSpec(128,nonce));
            cipher.updateAAD(AAD);
            return cipher;
        }catch(java.nio.charset.CharacterCodingException invalid){
            throw new IllegalArgumentException("В пароле есть некорректный символ.");
        }finally{
            Arrays.fill(normalized,'\0');
            if(spec!=null)spec.clearPassword();
            if(key!=null)Arrays.fill(key,(byte)0);
        }
    }

    private MemoryTransferCrypto(){}
}
