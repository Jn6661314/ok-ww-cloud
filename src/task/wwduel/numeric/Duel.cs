// Numerical model of the local rules, independent of the client and its input layer.
using System;
using System.Numerics;
using System.IO;
using System.Text.Json;
using System.Threading.Tasks;
using System.Runtime.CompilerServices;

namespace DuelLab {
public sealed class Tables {
    public int[][] hands, weights;
    public double[][][] ev;
    public int threads;
}
public sealed class Job {
    // Opt in per matchup. The margin (seconds) prevents marginal policy changes.
    public double? cut;
    public int[] hp, dice, items;
    public int id, health, rank, level, core, policy, weather, maxHot, samples, seed;
    public int scenario=-1, forceRule=-1, offset=0;
    public bool trace,collect,timing;
    public float[] tune;
    public int[] enemyDice, enemyItems;
    public int enemyCore=0, enemyLevel=0, enemyPolicy=-1;
}
public sealed class Result {
    public int wins, turns, rolls, enemyRolls, selected, busts, hot, oneTurn, draws, lastLives;
    public int[] scenarioWins=new int[3];
    public int enemyTurns,settlements;
    public byte[] outcomes,events;
    public long ticks, winningTicks, losingTicks;
    public System.Collections.Generic.List<string> trace;
}
public struct RandomStream {
    private ulong state;
    public RandomStream(ulong key) {state=key;}
    [MethodImpl(MethodImplOptions.AggressiveInlining)]
    public int Draw(int n) {
        ulong z=(state+=0x9e3779b97f4a7c15UL);
        z=(z^(z>>30))*0xbf58476d1ce4e5b9UL;
        z=(z^(z>>27))*0x94d049bb133111ebUL;
        return (int)((((z^(z>>31))>>32)*(ulong)n)>>32);
    }
}
public sealed class Gear {
    public int[] dice;
    public ulong items;
    public int core, level, policy, n, maxHot;
    internal Forecast book;
    internal int[] map;
    public bool pale;
    public float[] tune;
    public Gear(int c,int l,int[] d,int[] b,int policy,int limit) {
        core=c; level=l; this.policy=policy; maxHot=limit;
        foreach(int i in b)items|=1UL<<i;
        pale=Array.TrueForAll(d,x=>x==1);
        dice=d;
        if(c==1 && Has(36)){dice=(int[])d.Clone();Array.Resize(ref dice,d.Length+1); dice[d.Length]=1;}
        n=dice.Length;
        if(n>8||n<1) throw new InvalidDataException("invalid pool");
    }
    [MethodImpl(MethodImplOptions.AggressiveInlining)]
    public bool Has(int id) => (items&(1UL<<id))!=0;
}
public struct Fighter {
    public Gear gear;
    public int round, hp, cap, stage, marks, bonus, heat2, oppRolls, elixirTriggers, paleChange;
    public bool revived, usedShip, busted;
    public Fighter(Gear g,int baseHp) {
        this=default; gear=g;
        cap=baseHp+(g.Has(28)?400:0);
        if(g.Has(40)&&g.pale) cap=cap*13/10;
        hp=cap;
    }
}
public struct Turn {
    public int faces, curse, points, taken, hot, elixir, vials, parity, used, damageLost, prevKind, chain;
    public bool star, blazing, freeBust;
}
public struct Shape {
    public int score, flags, ones, fives, pairs, elix, pairbase, straightbase, same, salt, clean, even;
    public Shape(int[] r) {
        score=r[2]+1;flags=r[3];ones=r[4];fives=r[5];pairs=r[6];elix=r[7];pairbase=r[8];straightbase=r[9];
        same=r[10];salt=r[11];clean=r[12];even=r[13];
    }
}
public struct Move {
    public int mask, kept, value, settle, direct, heal, cost, energy, elix, parity, traits, spent;
    public bool reroll, wild;
    public double util;
}
// One observation in, one advisory mask out. This process has no input controller.
public sealed class Board {
    public double? cut;
    public int bars,heat2;
    public int[] dice, items, pips, legal;
    public int hp, cap, enemy, enemyCap, core, level, policy, round, phase, weather, spent;
    public int points, taken, vials, faces, hot, elixir, marks, curse;
    public bool star,blazing,busted;
    public float[] tune;
}
public static partial class Lab {
    static Move Recommend(Board s) {
        var g=s.weather==40117?new Gear(1,1,s.dice,Array.Empty<int>(),s.policy,-1):
                               new Gear(s.core,s.level,s.dice,s.items,s.policy,-1);
        g.tune=s.tune;
        Prepare(g,s.weather);
        var p=new Fighter(g,s.cap){hp=s.hp,cap=s.cap,marks=s.marks,busted=s.busted,heat2=s.heat2};
        var q=new Fighter{hp=s.enemy,cap=s.enemyCap,stage=s.phase};
        var t=new Turn{points=s.points,taken=s.taken,hot=s.hot,elixir=s.elixir,used=s.spent,
            faces=s.faces,vials=s.vials,chain=s.vials,star=s.star,blazing=s.blazing,curse=s.curse};
        return Choose(p,q,s.pips,(1<<s.pips.Length)-1,t,s.weather,s.phase,s.round,
                      Profile(g,t.elixir),true,s.taken==0?0:255,s.legal,cut:s.cut,bars:s.bars);
    }
    static readonly int[] Units={0,1,9,81,729,6561,59049};
    static int[] codeIndex=new int[531441];
    static Shape[][] Hands;
    static double[][][] Values;
    static int[][] Weights;
    static int[] totals;
    static int threads;
    static void Init(Tables p) {
        Values=p.ev; Weights=p.weights; threads=p.threads;
        totals=new int[p.weights.Length];
        for(int i=1;i<totals.Length;i++) foreach(int x in Weights[i]) totals[i]+=x;
        int n=0;
        foreach(var r in p.hands) if(codeIndex[r[1]]==0) codeIndex[r[1]]=++n;
        Hands=new Shape[Values.Length][];
        for(int j=0;j<Hands.Length;j++)Hands[j]=new Shape[n+1];
        foreach(var r in p.hands) Hands[r[0]][codeIndex[r[1]]]=new Shape(r);
    }
    public static void Serve(){
        var opts=new JsonSerializerOptions{IncludeFields=true};
        Init(JsonSerializer.Deserialize<Tables>(Console.ReadLine(),opts));
        Console.WriteLine("\"ready\"");
        string line;
        while((line=Console.ReadLine())!=null){
            if(line.Length>0 && line[0]=='{'){
                var state=JsonSerializer.Deserialize<Board>(line,opts);
                var mv=Recommend(state);
                Console.WriteLine(JsonSerializer.Serialize(new[]{mv.mask,mv.reroll?1:0,mv.value,mv.settle,mv.direct},opts));
                continue;
            }
            var jobs=JsonSerializer.Deserialize<Job[]>(line,opts);
            var results=new Result[jobs.Length];
            Parallel.For(0,jobs.Length,new ParallelOptions{MaxDegreeOfParallelism=threads},
                         i=>{try{results[i]=Run(jobs[i]);}catch(Exception ex){
                             Console.Error.WriteLine(jobs[i].id+" "+ex.ToString());throw;
                         }});
            Console.WriteLine(JsonSerializer.Serialize(results,opts));
        }
    }
    static int Face(int id, ref RandomStream rnd) {
        if(id!=33 && id!=34 && id!=38) return 1+rnd.Draw(6);
        int v=rnd.Draw(totals[id]);
        for(int i=0;i<6;i++)if((v-=Weights[id][i])<0)return i+1;
        throw new InvalidDataException();
    }
    static int Draw(Gear g,Span<int> f,int active,ref Turn t,ref Fighter p,int rule,
                    ref RandomStream rnd,ref int usedYellow) {
        int gold=0, obs=-1, am1=-1, am2=-1, smoke=-1;
        bool single=BitOperations.PopCount((uint)active)==1;
        int sum=0;
        for(int i=0;i<g.n;i++) {
            int bit=1<<i;
            if((active&bit)==0)continue;
            int id=g.dice[i],last=f[i],v=Face(id,ref rnd);
            switch(id) {
            case 2: if(t.elixir>0 && t.hot==0)v=t.elixir;break;
            case 9: if((t.hot==0||g.core==8)&&!single)gold=bit;break;
            case 10: if(obs<0)obs=i;else if(rnd.Draw(2)==0)v=f[obs];break;
            case 15: if(am1<0)am1=i;else if(rnd.Draw(2)==0){
                int u=f[am1]; v=u==6?5:u==1?2:u+(rnd.Draw(2)*2-1);
            } break;
            case 17: if(am2<0)am2=i;else {int u=rnd.Draw(5)+1;v=u>=f[am2]?u+1:u;}break;
            case 27: if(single&&p.marks>=2)v=rnd.Draw(2)==0?1:5;break;
            case 28: if(single&&p.marks>=2)v=1+2*rnd.Draw(3);break;
            case 35: if(last>0&&(usedYellow&bit)==0){v=last;usedYellow|=bit;}break;
            case 36: if(last>0){int u=rnd.Draw(5)+1;v=u>=last?u+1:u;}break;
            case 37: if(smoke<0)smoke=i;else v=7-f[smoke];break;
            }
            f[i]=v;
        }
        if(gold!=0){
            int pool=active^gold, count=rnd.Draw(BitOperations.PopCount((uint)pool));
            while(count-->0)pool&=pool-1;
            f[BitOperations.TrailingZeroCount((uint)gold)]=f[BitOperations.TrailingZeroCount((uint)pool)];
        }
        int eligible=0;
        for(int i=0;i<g.n;i++) if((active&(1<<i))!=0){
            if(f[i]==5&&rule==40107) f[i]=6;
            if(rule==40401 && t.taken==0 && f[i]!=1 && f[i]!=5)eligible|=1<<i;
        }
        if(eligible!=0){
            int n=rnd.Draw(BitOperations.PopCount((uint)eligible));
            while(n-->0)eligible&=eligible-1;
            f[BitOperations.TrailingZeroCount((uint)eligible)]=5;
        }
        for(int i=0;i<g.n;i++) if((active&(1<<i))!=0){
            sum+=f[i];
            if(f[i]==1&&rule==40208)p.hp-=150;
        }
        return sum;
    }
    static int Profile(Gear g,int elixir) {
        return g.core switch {
            2=>g.level, 4=>3+g.level, 5=>6+g.level, 3=>elixir==2?10:elixir==3?11:elixir==4?12:13, _=>0
        };
    }
    // A separate scenario for uncertain NPC gear; the boss emblem mapping is a hypothesis
    // based on their drops, first three confirmed visually. Never reads account data.
    static Gear Opponent(Job j,int scenario,int phase) {
        int boss=j.id>=250230&&j.id<=250236?j.id-250229:0;
        int c=boss switch {1=>2,2=>4,3=>3,4=>5,5=>6,6=>7,7=>8,_=>1};
        int level=j.rank>=6?3:j.rank>=4?2:1;
        if(boss==0) c=j.weather switch {
            0 or 40305 or 40201=>1, 40210 or 40206 or 40106 or 40203 or 40108=>2,
            40107 or 40209 or 40114 or 40205=>4, 40109 or 40104 or 40301=>3, 40102=>5,
            _=>scenario==1?4:scenario==2?3:2
        };
        int[] d= j.rank<3 ? new[]{1,1,1,33,35,1} : new[]{1,1,33,38,35,1};
        if(j.rank>=5||scenario==1) d=new[]{1,38,33,13,1,18};
        if(j.rank>=7||scenario==1&&j.rank>=4) d=new[]{9,38,33,13,1,18};
        if(boss==1) d=new[]{1,1,33,36,15,15};
        if(boss==2) d=new[]{9,10,10,33,15,15};
        if(boss==3) d=new[]{2,3,5,6,13,1};
        if(boss==4) d=new[]{14,15,15,17,17,16};
        if(boss==5) d=new[]{19,22,25,20,21,1};
        if(boss==6) d=new[]{26,27,29,31,32,1};
        if(boss==7) d=new[]{38,38,10,10,33,33,9,14};
        int[] items= j.rank>=6?new[]{1,4,29}:j.rank>=4?new[]{1,4}:new[]{1};
        if(scenario==0&&boss==0&&j.rank<=2)items=Array.Empty<int>();
        if(scenario==2&&boss!=7){d=new[]{38,33,33,7,18,1};
           items=j.rank<4?new[]{25}:j.rank<6?new[]{25,1}:new[]{25,1,6};
        }
        if(j.enemyDice!=null)d=j.enemyDice;
        if(j.enemyCore>0)c=j.enemyCore;
        return new Gear(c,j.enemyLevel>0?j.enemyLevel:(scenario==1&&boss>0?3:level),d,j.enemyItems??items,
            j.enemyPolicy>=0?j.enemyPolicy:scenario==1?1:3,j.maxHot);
    }
}
}
