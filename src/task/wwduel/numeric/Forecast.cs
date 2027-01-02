using System;
using System.Collections.Concurrent;
using System.Numerics;
using System.Threading;

namespace DuelLab {
// A table row represents the *remaining dice*, not just their count. Two columns
// per score bin estimate bankable points and the chance of reaching a target.
internal sealed class Forecast {
    public const int Step=50, Top=80;
    public readonly float[][] ev,reach;
    public readonly float[] bust;
    public Forecast(int count) {
        ev=new float[count][];reach=new float[count][];bust=new float[count];
        for(int i=0;i<count;i++){ev[i]=new float[Top+1];reach[i]=new float[Top+1];}
    }
}
public static partial class Lab {
    static readonly ConcurrentDictionary<string,Lazy<Forecast>> cache=new();
    static void Prepare(Gear g,int rule) {
        if(rule==40117&&g.tune?.Length is 49 or 50){
            MapRace(g);
            if(g.tune.Length==50&&g.map==null)throw new InvalidOperationException("unexpected no-emblem deck");
        }
        if(g.tune==null||g.tune.Length!=48||g.n!=6)return;
        int[] d=(int[])g.dice.Clone();Array.Sort(d);
        string key=$"{rule}/{g.core}/{g.level}/{g.items}/{string.Join(',',d)}";
        g.book=cache.GetOrAdd(key,_=>new Lazy<Forecast>(()=>Build(d,g,rule),
                  LazyThreadSafetyMode.ExecutionAndPublication)).Value;
        // During screen recognition active dice can have a new ordering every roll.
        g.map=new int[64];int used=0;
        for(int i=0;i<6;i++){
            int j=0;while(j<6&&(d[j]!=g.dice[i]||(used&(1<<j))!=0))j++;
            if(j==6)throw new InvalidOperationException("unmatched die");
            used|=1<<j;g.map[1<<i]=1<<j;
        }
        for(int k=1;k<64;k++)g.map[k]=g.map[k&(k-1)]|g.map[k&-k];
        // A single remaining copy of an identical pair must have one value.
        // The screen does not carry the original slot identity across rolls.
        for(int i=1;i<6;i++)if(d[i]==d[i-1]){
            int both=3<<(i-1);
            for(int k=1;k<64;k++)if((g.map[k]&both)==(1<<i))g.map[k]^=both;
        }
    }
    struct Edge {
        internal int state, shift, earned, cash, paid, need, score;
    }
    const int S=Forecast.Step,T=Forecast.Top;
    static int Key(int vials,int elixir,int hot,int bits) {
        int kind=elixir==0?0:4*(elixir==6?3:elixir-2)+Math.Min(vials,3);
        return kind*128+(hot==0?0:64)+bits;
    }
    // Frozen quadrature samples. Separate from all simulated matches; never
    // read any draws for the actual player, opponent or next turn.
    static Forecast Build(int[] d,Gear src,int rule){
        Gear g=new Gear(src.core,src.level,d,Array.Empty<int>(),1,-1){items=src.items};
        bool potion=g.core==3;
        Forecast z=new Forecast(potion?16*128:128);
        int[] potions=potion?new[]{2,3,4,6}:new[]{0};
        int sugar=g.Has(21)?30:0;
        bool keep=g.Has(18);
        // These rules apply a further transform after settlement, outside the shop trial.
        bool threshold=(g.Has(25)||g.Has(26)) && rule!=40303 && rule!=40110 && rule!=40206;
        var rng=new RandomStream(1799517145896337UL);
        var moves=new Move[64];
        int[] faces=new int[6];
        var p=new Fighter(g,5000);var q=new Fighter(g,5300);
        var edges=new Edge[64*1600];
        var ends=new int[1600];
        for(int hot=1;hot>=0;hot--)
        foreach(int ep in potions)
        for(int spent=potion?3:0;spent>=0;spent--) {
            int profile=Profile(g,ep);
            int start=Key(spent,ep,hot,0);
            int[] drawCount=new int[64],edgeOffset=new int[64],rowOffset=new int[64];
            int pos=0,nrows=0;
            for(int active=1;active<64;active++){
                int count=Count(active);
                int samples=count switch {1=>288,2=>360,3=>432,4=>480,5=>640,_=>1520};
                drawCount[active]=samples;
                edgeOffset[active]=pos;rowOffset[active]=nrows;
                if(nrows+samples>=ends.Length)Array.Resize(ref ends,ends.Length*2);
                Turn t=new Turn{hot=hot,elixir=ep,vials=spent,used=255,taken=4};
                int busts=0;
                for(int a=0;a<samples;a++) {
                    int yellow=255;
                    Array.Clear(moves);Array.Clear(faces);
                    Draw(g,faces,active,ref t,ref p,rule,ref rng,ref yellow);
                    Choose(p,q,faces,active,t,rule,0,4,profile,true,yellow,null,moves);
                    if(pos+64>=edges.Length)Array.Resize(ref edges,edges.Length*2);
                    int before=pos;
                    for(int m=active;m!=0;m=(m-1)&active){
                        ref Move mv=ref moves[m];
                        if(mv.mask==0)continue;
                        int left=active^m;
                        int nxt=Key(spent+mv.elix,ep,left==0?1:hot,left==0?63:left);
                        int bonus=left==0?Hot(g,rule,mv.value,hot):0;
                        int increment=mv.value+bonus+sugar;
                        int shift=(increment+S/2)/S;
                        // Zero-score elixir choices with a zero shift exhaust a
                        // trigger or consume a proper subset, so no cycle is introduced.
                        if(nxt>=start+active&&nxt<start+64&&shift==0)shift=1;
                        int direct=mv.direct;
                        edges[pos++]=new Edge{state=nxt,shift=shift,earned=increment-S*shift,
                          cash=mv.settle,score=mv.value,paid=direct+mv.heal*3/4-mv.cost,
                          need=Math.Max(0,(increment+direct+S/2)/S)};
                    }
                    if(pos==before)busts++;
                    ends[nrows++]=pos;
                }
                z.bust[start+active]=(float)busts/samples;
            }
            // Bank value runs backwards. The probability of closing a gap runs forwards.
            for(int gap=0;gap<=T;gap++) {
                int bank=T-gap;
                for(int active=1;active<64;active++){
                    int rid=start+active;
                    int e=edgeOffset[active],row=rowOffset[active],n=drawCount[active];
                    double v=0,prob=0;
                    for(int trial=0;trial<n;trial++){
                        int until=ends[row+trial];float best=0,reach=0;
                        if(keep && e==until)best=bank*S*15/100;
                        for(;e<until;e++) {
                            ref Edge a=ref edges[e];
                            int k=a.state;
                            float next=z.ev[k][Math.Min(T,bank+a.shift)]+a.earned;
                            if(bank+a.shift>T)next+=(bank+a.shift-T)*S*(1-z.bust[k]);
                            int cash=a.cash+bank*S;
                            // The exported move started with an empty bank. Reprice once at the
                            // actual bank, keeping hot-roll bonuses out of immediate settlement.
                            if(threshold)cash+=ShopPoints(g,a.score+bank*S)-ShopPoints(g,a.score);
                            best=Math.Max(best,a.paid+Math.Max(cash,next));
                            float take=(a.cash+a.paid>=gap*S)?1:z.reach[k][Math.Max(0,gap-a.need)];
                            reach=Math.Max(reach,take);
                        }
                        v+=best;prob+=reach;
                    }
                    z.ev[rid][bank]=(float)(v/n);
                    z.reach[rid][gap]=(float)(prob/n);
                }
            }
        }
        return z;
    }
    static double Project(Gear g,int bits,in Turn t,int bank,int damage,int vials,int cash,int enemy,int hp,
                          int health,int cap,int percent,double old,int phase,int kept){
        var c=g.tune;var z=g.book;
        int state=Key(t.vials+vials,t.elixir,bits==0?1:t.hot,bits==0?63:g.map[bits]);
        int start=bank+(g.Has(21)?30:0);
        int k=Math.Min(T-1,start/S);
        double scale=percent*.01;
        double v=z.ev[state][k]+(z.ev[state][k+1]-z.ev[state][k])*(start/(double)S-k);
        int target=Math.Min(cap,Math.Max(0,enemy-damage));
        double need=Math.Max(0,target/scale-start);
        int l=Math.Min(T-1,(int)(need/S));
        double chance=z.reach[state][l]+(z.reach[state][l+1]-z.reach[state][l])*Math.Min(1,need/S-l);
        double bust=z.bust[state];
        double pivotal=hp<=1800?1:0;
        double behind=enemy>hp?1:0;
        double credit=c[30]+c[31]*pivotal+c[32]*behind+c[33]*(phase>0?1:0);
        double pred=scale*v;
        pred-=c[34]*Math.Max(0,pred-target);
        pred+=chance*(c[35]+c[36]*pivotal+c[37]*behind);
        pred-=bust*(c[38]+c[39]*bank*.001);
        pred+=c[40]+c[41]*Math.Min(3,bank*.001)+c[42]*kept;
        if(bits==0)pred+=c[43];
        if(t.hot>0)pred+=c[44];
        if(cash+450>=target)pred+=c[45];
        if(hp*3<health*2)pred+=c[46];
        if(bust==0)pred+=c[47];
        return old+(pred-old)*Math.Clamp(credit,0,1.25);
    }
}
}
