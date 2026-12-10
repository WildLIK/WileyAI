package ru.wildlik.wileyai.mobile;

/** Phone-side reconciliation for one selected category and paired epoch. Digests contain no text. */
final class MemoryPeerMerge {
    static final String DELETED="deleted",WITHDRAWN="withdrawn";
    record Baseline(String head,String digest,boolean conflict) {}
    record Pending(String base,String digest) {}
    enum Decision { ACKNOWLEDGE, CONFLICT, REPLAY, APPLY }

    static Decision incoming(Baseline known,Pending pending,String local,String remoteHead,String remote,
                             boolean useRemote){
        if(local.equals(DELETED)||local.equals(remote))return Decision.ACKNOWLEDGE;
        // The PC already committed the previous upload. Advance its baseline without replacing a newer phone edit.
        if(pending!=null&&pending.base().equals(known.head())&&pending.digest().equals(remote))return Decision.ACKNOWLEDGE;
        if(remoteHead.equals(known.head())&&!known.conflict())return Decision.REPLAY;
        if(local.equals(WITHDRAWN)||!(useRemote&&known.conflict())&&!local.equals(known.digest()))return Decision.CONFLICT;
        return Decision.APPLY;
    }

    static boolean canUpload(Baseline known,String local,boolean exists){
        if(known.digest().equals(local)||known.digest().equals(WITHDRAWN))return false;
        if(!exists)return local.equals(DELETED)&&!known.head().isEmpty();
        return !known.conflict()&&!local.equals(WITHDRAWN);
    }

    private MemoryPeerMerge(){}
}
