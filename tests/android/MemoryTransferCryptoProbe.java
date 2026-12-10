package ru.wildlik.wileyai.mobile;

import java.nio.charset.StandardCharsets;
import java.util.Base64;

public final class MemoryTransferCryptoProbe {
    public static void main(String[] args) throws Exception {
        byte[] salt=new byte[16],nonce=new byte[12],plain="Тест межплатформенной памяти".getBytes(StandardCharsets.UTF_8);
        for(int i=0;i<salt.length;i++)salt[i]=(byte)i;
        for(int i=0;i<nonce.length;i++)nonce[i]=(byte)(i+16);
        var result=MemoryTransferCrypto.seal("WileyАI-２.５🔒".toCharArray(),plain,salt,nonce);
        if(args.length>0){
            byte[] expected=Base64.getDecoder().decode(args[0]);
            check(java.util.Arrays.equals(expected,result.ciphertext()),"cross-platform vector");
        }
        check(java.util.Arrays.equals(plain,MemoryTransferCrypto.open("WileyАI-2.5🔒".toCharArray(),result)),"normalize password and decode");
        check(rejects(result,"another-password"),"reject wrong password");
        var damaged=result.ciphertext().clone();damaged[4]^=1;
        check(rejects(new MemoryTransferCrypto.Sealed(salt,nonce,damaged),"WileyАI-2.5🔒"),"reject damaged ciphertext");
        check(rejects(new MemoryTransferCrypto.Sealed(new byte[15],nonce,result.ciphertext()),"WileyАI-2.5🔒"),"reject invalid salt");
        if(args.length>1){
            Base64.Decoder decoder=Base64.getDecoder();
            var shared=new MemoryTransferCrypto.Sealed(decoder.decode(args[2]),decoder.decode(args[3]),decoder.decode(args[4]));
            byte[] decoded=MemoryTransferCrypto.open(new String(decoder.decode(args[1]),StandardCharsets.UTF_8).toCharArray(),shared);
            System.out.print(Base64.getEncoder().encodeToString(decoded));
        }
    }

    private static boolean rejects(MemoryTransferCrypto.Sealed sealed,String password){
        try{MemoryTransferCrypto.open(password.toCharArray(),sealed);return false;}
        catch(IllegalArgumentException|java.security.GeneralSecurityException rejected){return true;}
    }

    private static void check(boolean value,String label){if(!value)throw new AssertionError(label);}
}
