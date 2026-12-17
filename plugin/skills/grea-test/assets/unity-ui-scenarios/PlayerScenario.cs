#if UNITY_EDITOR || DEVELOPMENT_BUILD
using System;
using System.Collections.Generic;
using System.Text.RegularExpressions;
using UnityEngine;

namespace GameValidation
{
    [Serializable] public sealed class PlayerScenario
    {
        public int schemaVersion;
        public string id;
        public ScenarioStep[] steps;
        public void Validate()
        {
            if(schemaVersion!=1 || string.IsNullOrWhiteSpace(id) || steps==null || steps.Length==0 || steps.Length>500)
                throw new ArgumentException("Expected a bounded version-1 scenario");
            var ids=new HashSet<string>();
            int count=0;
            ValidateSteps(steps,ids,ref count,0);
        }
        static void ValidateSteps(ScenarioStep[] rows,HashSet<string> ids,ref int count,int conditionalDepth)
        {
            foreach(var step in rows)
            {
                if(++count>500)throw new ArgumentException("The complete scenario tree exceeds 500 nodes");
                if(step==null || !Regex.IsMatch(step.id??"","^[a-zA-Z0-9][a-zA-Z0-9_-]{0,79}$") || !ids.Add(step.id) || float.IsNaN(step.timeoutSeconds) || step.timeoutSeconds<=0 || step.timeoutSeconds>120)
                    throw new ArgumentException("Steps require unique IDs and a timeout in (0,120]");
                if(float.IsNaN(step.stableSeconds)||step.stableSeconds<0||step.stableSeconds>10||step.stableSeconds>=step.timeoutSeconds||step.stableSeconds>0&&step.action!="wait")
                    throw new ArgumentException("Stable observation requires a wait and a finite duration below its deadline (maximum 10 seconds)");
                if(float.IsNaN(step.dragSeconds)||step.dragSeconds<0||step.dragSeconds>10||
                    float.IsNaN(step.endHoldSeconds)||step.endHoldSeconds<0||step.endHoldSeconds>5||
                    step.dragSeconds+step.endHoldSeconds>=step.timeoutSeconds||
                    (step.dragSeconds>0||step.endHoldSeconds>0)&&step.action!="drag")
                    throw new ArgumentException("Drag timing requires bounded durations below the step deadline");
                if(!string.IsNullOrEmpty(step.readyCondition)&&step.action!="clickUntil")throw new ArgumentException("Readiness condition applies only to clickUntil");
                if(step.action!="if"&&step.steps!=null&&step.steps.Length!=0)throw new ArgumentException("Only if may contain child steps");
                switch(step.action)
                {
                    case "if":
                        if(string.IsNullOrEmpty(step.condition)||step.equals==null||step.steps==null||step.steps.Length==0||conditionalDepth>=3)
                            throw new ArgumentException("An if requires one read condition, nonempty child steps and at most three conditional levels");
                        ValidateSteps(step.steps,ids,ref count,conditionalDepth+1);break;
                    case "wait": case "assert": case "check":
                        if(string.IsNullOrEmpty(step.condition)||step.equals==null)throw new ArgumentException("An explicit condition and expected value are required");break;
                    case "click": case "type": case "drag": case "reveal": case "clickUntil":
                        if(string.IsNullOrEmpty(step.target))throw new ArgumentException("An explicit target is required");
                        if(step.action=="drag"&&string.IsNullOrEmpty(step.destination))throw new ArgumentException("Drag destination required");
                        if(step.action=="reveal"&&(string.IsNullOrEmpty(step.destination)||step.maxActions<1||step.maxActions>100))throw new ArgumentException("Reveal needs a single-axis viewport and bounded gestures");
                        if(step.action=="type"&&(step.text==null||step.text.Length>256))throw new ArgumentException("Bounded text required");
                        if(step.action=="clickUntil"&&(step.maxActions<1||step.maxActions>100||string.IsNullOrEmpty(step.condition)||step.equals==null))throw new ArgumentException("Bounded click loop requires a stop condition");
                        break;
                    case "capture":break;
                    default:throw new ArgumentException("Unsupported UI action: "+step.action);
                }
            }
        }
    }
    [Serializable] public sealed class ScenarioStep
    {
        public string id,action,target,destination,text,condition,equals,readyCondition;
        public float timeoutSeconds=20;
        public float stableSeconds,dragSeconds,endHoldSeconds;
        public int maxActions=30;
        public ScenarioStep[] steps;
    }
    public interface IPlayerScenarioAdapter
    {
        RectTransform Resolve(string target);
        string Read(string condition);
        string Observe();
        void ValidateEnvironment();
    }
    public static class PlayerScenarioAdapter
    {
        public static IPlayerScenarioAdapter Current;
    }
    [Serializable] public sealed class StepResult
    {
        public string id,status,detail,observation,screenshot;
        public string parentId;
        public bool conditionEvaluated,branchTaken;
        public float seconds;
        public int actions;
    }
    [Serializable] public sealed class ScenarioResult
    {
        public int schemaVersion=1;
        public string scenarioId,status="running",error,inputBoundary="Unity InputSystem synthetic devices -> normal EventSystem/UI -> existing game command pipeline";
        public bool nativeDesktopInput=false;
        public string textBoundary="TMP_InputField character editing events after InputSystem pointer focus; no direct text assignment";
        public string scenarioSha256;
        public List<StepResult> steps=new List<StepResult>();
    }
}
#endif
