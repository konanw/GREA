using System.Collections.Generic;
using UnityEngine;
using UnityEngine.UI;

namespace Grea
{
    [RequireComponent(typeof(CanvasRenderer))]
    public sealed class CreatorDrawing : MaskableGraphic
    {
        readonly List<List<Vector2>> paths=new List<List<Vector2>>();
        readonly List<Vector2> vertices=new List<Vector2>();
        readonly List<Color32> colors=new List<Color32>();
        readonly List<int> triangles=new List<int>();
        List<Vector2> path;
        public float lineWidth=1;
        public Color32 fillColor=Color.white,strokeColor=Color.black;
        public void Move(float x,float y) { path=new List<Vector2>{new Vector2(x,y)};paths.Add(path); }
        public void Line(float x,float y) { if(path==null)Move(x,y);else path.Add(new Vector2(x,y)); }
        public void Close() { if(path!=null && path.Count>1 && path[0]!=path[path.Count-1]) path.Add(path[0]); }
        public void Rectangle(float x,float y,float w,float h) {Move(x,y);Line(x+w,y);Line(x+w,y+h);Line(x,y+h);Close();}
        public void Ellipse(float x,float y,float w,float h) {
            Move(x+w,y);
            for(int i=1;i<48;i++){float angle=2*Mathf.PI*i/48;Line(x+w*Mathf.Cos(angle),y+h*Mathf.Sin(angle));}
            Close();
        }
        public void Curve(Vector2 control,Vector2 end,Vector2? second=null) {
            if(path==null)Move(0,0);
            Vector2 start=path[path.Count-1];
            for(int i=1;i<=24;i++){
                float t=i/24f,u=1-t;
                path.Add(second.HasValue?u*u*u*start+3*u*u*t*control+3*u*t*t*second.Value+t*t*t*end:u*u*start+2*u*t*control+t*t*end);
            }
        }
        public void Clear() {paths.Clear();path=null;vertices.Clear();colors.Clear();triangles.Clear();SetVerticesDirty();}
        static float Cross(Vector2 a,Vector2 b,Vector2 c) => (b.x-a.x)*(c.y-a.y)-(b.y-a.y)*(c.x-a.x);
        int Vertex(Vector2 p,Color32 c) {vertices.Add(p);colors.Add(c);return vertices.Count-1;}
        void Triangle(int a,int b,int c) {triangles.Add(a);triangles.Add(b);triangles.Add(c);}
        void Fill(List<Vector2> points) {
            int count=points.Count;
            if(count>1 && points[0]==points[count-1])count--;
            if(count<3)return;
            float area=0;
            for(int i=0;i<count;i++) {var a=points[i];var b=points[(i+1)%count];area+=a.x*b.y-b.x*a.y;}
            var polygon=new List<int>(); int first=vertices.Count;
            for(int i=0;i<count;i++){Vertex(points[i],fillColor);polygon.Add(area>=0?i:count-1-i);}
            while(polygon.Count>2) {
                bool clipped=false;
                for(int j=0;j<polygon.Count;j++){
                    int a=polygon[(j+polygon.Count-1)%polygon.Count],b=polygon[j],c=polygon[(j+1)%polygon.Count];
                    if(Cross(points[a],points[b],points[c])<=0)continue;
                    bool inside=polygon.Exists(k=>k!=a && k!=b && k!=c && Cross(points[a],points[b],points[k])>=0 &&
                        Cross(points[b],points[c],points[k])>=0 && Cross(points[c],points[a],points[k])>=0);
                    if(inside)continue;
                    Triangle(first+a,first+b,first+c);polygon.RemoveAt(j);clipped=true;break;
                }
                if(!clipped)break;
            }
        }
        public void Draw(bool fill) {
            foreach(var p in paths) {
                if(fill){Fill(p);continue;}
                for(int i=1;i<p.Count;i++){
                    var d=(p[i]-p[i-1]).normalized;
                    var n=new Vector2(-d.y,d.x)*(lineWidth*.5f);
                    int first=Vertex(p[i-1]+n,strokeColor);
                    Vertex(p[i-1]-n,strokeColor);Vertex(p[i]-n,strokeColor);Vertex(p[i]+n,strokeColor);
                    Triangle(first,first+1,first+2);Triangle(first,first+2,first+3);
                }
            }
            SetVerticesDirty();
        }
        protected override void OnPopulateMesh(VertexHelper vh) {
            vh.Clear();
            for(int i=0;i<vertices.Count;i++)vh.AddVert(vertices[i],colors[i],Vector2.zero);
            for(int i=0;i<triangles.Count;i+=3)vh.AddTriangle(triangles[i],triangles[i+1],triangles[i+2]);
        }
    }
}
