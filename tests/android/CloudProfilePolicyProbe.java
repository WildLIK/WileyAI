package ru.wildlik.wileyai.mobile;

public final class CloudProfilePolicyProbe {
    public static void main(String[] args) {
        String old="https://api.example.test/v1",other="https://other.example.test/v1",credential="fixture_current_key";
        check(CloudProfilePolicy.credential(old,credential,old,"",false).equals(credential));
        check(CloudProfilePolicy.credential(old,credential,old,"",true).isEmpty());
        check(CloudProfilePolicy.credential(old,credential,other,"fixture_other_key",false).equals("fixture_other_key"));
        check(CloudProfilePolicy.credential(null,"",other,"",false).isEmpty());
        check(CloudProfilePolicy.credential(old,credential,other,"",true).isEmpty());
        boolean rejected=false;
        try{CloudProfilePolicy.credential(old,credential,other,"",false);}catch(IllegalArgumentException expected){rejected=true;}
        check(rejected);
        String a=CloudProfilePolicy.stamp("profile-a","edit-one"),b=CloudProfilePolicy.stamp("profile-b","edit-one");
        check(!a.equals(b));
        check(!a.equals(CloudProfilePolicy.stamp("profile-a","edit-two")));
        check(CloudProfilePolicy.isCurrent(a,a,true,false,false));
        check(!CloudProfilePolicy.isCurrent(a,b,true,false,false));
        check(!CloudProfilePolicy.isCurrent(a,a,true,false,true));
        check(!CloudProfilePolicy.isCurrent(a,a,true,true,false));
        check(!CloudProfilePolicy.isCurrent(a,a,false,false,false));
    }

    private static void check(boolean value){if(!value)throw new AssertionError("direct API profile invariant");}
}
