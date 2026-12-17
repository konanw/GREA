using System;
using GameValidation;
using NUnit.Framework;

namespace GameValidation.Tests
{
    public sealed class PlayerScenarioContractTests
    {
        static PlayerScenario Valid()=>new PlayerScenario{schemaVersion=1,id="entry",steps=new[]{new ScenarioStep{id="login",action="click",target="entry.submit",timeoutSeconds=10}}};
        [Test] public void BoundedUiOnlyScenarioIsValid()=>Assert.DoesNotThrow(()=>Valid().Validate());
        [TestCase("../outside")] [TestCase("bad/name")] [TestCase("")]
        public void ScreenshotStepCannotEscapeEvidenceDirectory(string id)
        {var s=Valid();s.steps[0].id=id;s.steps[0].action="capture";Assert.Throws<ArgumentException>(()=>s.Validate());}
        [Test] public void NoArbitraryMethodOrCommandExecution()
        {var s=Valid();s.steps[0].action="invoke";Assert.Throws<ArgumentException>(()=>s.Validate());}
        [Test] public void RepetitionNeedsFiniteCountAndExplicitStopCondition()
        {
            var s=Valid();s.steps[0].action="clickUntil";Assert.Throws<ArgumentException>(()=>s.Validate());
            s.steps[0].condition="dialogue.open";s.steps[0].equals="true";s.steps[0].maxActions=101;Assert.Throws<ArgumentException>(()=>s.Validate());
            s.steps[0].maxActions=20;Assert.DoesNotThrow(()=>s.Validate());
        }
        [Test] public void RevealNeedsAViewportAndBoundedRealGestures()
        {
            var s=Valid();
            var step=s.steps[0];
            step.action="reveal";
            Assert.Throws<ArgumentException>(()=>s.Validate());
            step.destination="ui.scroll";
            step.maxActions=5;
            Assert.DoesNotThrow(()=>s.Validate());
            step.maxActions=0;
            Assert.Throws<ArgumentException>(()=>s.Validate());
            step.maxActions=101;
            Assert.Throws<ArgumentException>(()=>s.Validate());
        }
        [Test] public void NoDuplicateStepsOrUnboundedWaits()
        {
            var s=Valid();s.steps=new[]{s.steps[0],s.steps[0]};Assert.Throws<ArgumentException>(()=>s.Validate());
            s=Valid();s.steps[0].timeoutSeconds=float.PositiveInfinity;Assert.Throws<ArgumentException>(()=>s.Validate());
            s.steps[0].timeoutSeconds=float.NaN;Assert.Throws<ArgumentException>(()=>s.Validate());
            s.steps[0].timeoutSeconds=0;Assert.Throws<ArgumentException>(()=>s.Validate());
        }
        [Test] public void DragTimingPreservesLegacyDefaultsAndRejectsUnboundedHolds()
        {
            var s=Valid();s.steps[0].action="drag";s.steps[0].destination="other.target";
            Assert.DoesNotThrow(()=>s.Validate());
            s.steps[0].dragSeconds=1;s.steps[0].endHoldSeconds=.8f;
            Assert.DoesNotThrow(()=>s.Validate());
            foreach(float duration in new[]{float.NaN,float.PositiveInfinity,-1,11})
            {s.steps[0].dragSeconds=duration;Assert.Throws<ArgumentException>(()=>s.Validate());}
            s.steps[0].dragSeconds=1;
            foreach(float duration in new[]{float.NaN,float.PositiveInfinity,-1,6})
            {s.steps[0].endHoldSeconds=duration;Assert.Throws<ArgumentException>(()=>s.Validate());}
            s.steps[0].endHoldSeconds=5;s.steps[0].dragSeconds=5;
            Assert.Throws<ArgumentException>(()=>s.Validate());
            s.steps[0].dragSeconds=1;s.steps[0].endHoldSeconds=.8f;s.steps[0].action="click";
            Assert.Throws<ArgumentException>(()=>s.Validate());
        }
        [Test] public void StableWaitCannotExceedItsDeadlineOrBeAppliedToInput()
        {
            var s=Valid();s.steps[0].stableSeconds=1;Assert.Throws<ArgumentException>(()=>s.Validate());
            s.steps[0].action="wait";s.steps[0].condition="ui.idle";s.steps[0].equals="true";
            Assert.DoesNotThrow(()=>s.Validate());
            foreach(float duration in new[]{float.NaN,float.PositiveInfinity,-1,10})
            {s.steps[0].stableSeconds=duration;Assert.Throws<ArgumentException>(()=>s.Validate());}
        }
        static ScenarioStep Branch(string id,params ScenarioStep[] children)=>new ScenarioStep{id=id,action="if",condition="ui.optional",equals="true",steps=children};
        [Test] public void ConditionalIdsAndBudgetsCoverTheWholeTree()
        {
            var s=Valid();s.steps=new[]{Branch("optional",s.steps[0])};Assert.DoesNotThrow(()=>s.Validate());
            s.steps[0].steps[0].id="optional";Assert.Throws<ArgumentException>(()=>s.Validate());
            var children=new ScenarioStep[499];
            for(int i=0;i<children.Length;i++)children[i]=new ScenarioStep{id="node"+i,action="capture"};
            s.steps=new[]{Branch("root",children)};Assert.DoesNotThrow(()=>s.Validate());
            s.steps=new[]{Branch("root",children),new ScenarioStep{id="overflow",action="capture"}};
            Assert.Throws<ArgumentException>(()=>s.Validate());
        }
        [Test] public void ConditionalNestingIsBoundedAndCannotHideInvalidActions()
        {
            var s=Valid();var leaf=s.steps[0];
            s.steps=new[]{Branch("first",Branch("second",Branch("third",leaf)))};Assert.DoesNotThrow(()=>s.Validate());
            s.steps=new[]{Branch("fourth",s.steps[0])};Assert.Throws<ArgumentException>(()=>s.Validate());
            s.steps=new[]{Branch("root",new ScenarioStep{id="invoke",action="invoke",target="arbitrary.method"})};
            Assert.Throws<ArgumentException>(()=>s.Validate());
        }
        [Test] public void OnlyAnExplicitConditionalCanContainNonemptySteps()
        {
            var s=Valid();s.steps[0].steps=new[]{new ScenarioStep{id="child",action="capture"}};
            Assert.Throws<ArgumentException>(()=>s.Validate());
            s.steps=new[]{Branch("empty")};Assert.Throws<ArgumentException>(()=>s.Validate());
            s.steps=new[]{Branch("missing",new ScenarioStep{id="child",action="capture"})};
            s.steps[0].condition=null;Assert.Throws<ArgumentException>(()=>s.Validate());
        }
    }
}
