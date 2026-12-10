package ru.wildlik.wileyai.mobile;

public final class MemoryPeerMergeProbe {
    public static void main(String[] args) {
        var known=new MemoryPeerMerge.Baseline("v1","old",false);
        var pending=new MemoryPeerMerge.Pending("v1","submitted");
        check(MemoryPeerMerge.incoming(known,pending,"edited later","v2","submitted",false)==MemoryPeerMerge.Decision.ACKNOWLEDGE);
        check(MemoryPeerMerge.incoming(known,pending,"edited later","v2","different",false)==MemoryPeerMerge.Decision.CONFLICT);
        check(MemoryPeerMerge.incoming(known,null,"old","v2","different",false)==MemoryPeerMerge.Decision.APPLY);
        check(MemoryPeerMerge.incoming(known,null,MemoryPeerMerge.DELETED,"v2","different",true)==MemoryPeerMerge.Decision.ACKNOWLEDGE);
        check(!MemoryPeerMerge.canUpload(new MemoryPeerMerge.Baseline("v2","old",true),"edited",true));
        check(MemoryPeerMerge.canUpload(new MemoryPeerMerge.Baseline("v2","old",true),MemoryPeerMerge.DELETED,false));
        check(!MemoryPeerMerge.canUpload(new MemoryPeerMerge.Baseline("","",false),MemoryPeerMerge.DELETED,false));
        check(MemoryPeerMerge.incoming(new MemoryPeerMerge.Baseline("v2","old",true),null,"edited","v2","different",true)==MemoryPeerMerge.Decision.APPLY);
        check(MemoryPeerMerge.incoming(new MemoryPeerMerge.Baseline("v2","old",true),null,MemoryPeerMerge.WITHDRAWN,"v2","different",true)==MemoryPeerMerge.Decision.CONFLICT);
    }

    private static void check(boolean value){if(!value)throw new AssertionError("memory sync invariant");}
}
