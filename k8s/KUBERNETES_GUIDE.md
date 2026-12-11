# Ushma on Kubernetes (Amazon EKS): step by step

Run every command in cmd from the `mhw-cloud` folder unless it says otherwise.
Region is us-east-1, account 548185497067.

## What runs where
| Part | Image (ECR) | Runs on |
|---|---|---|
| Website and API | mhw-api:k8s | EKS Deployment, 2 pods, behind a load balancer |
| Weekly training | mhw-train:latest | EKS CronJob, Thursday 19:30 IST, 3 pods at once |
| Weekly alert check | mhw-alert:latest | EKS CronJob, Thursday 19:50 IST |
| Daily ingest + detect | mhw-ingest, mhw-detect | still Lambda + Step Functions (36 short jobs in parallel is what Lambda is best at) |

## 0. Tools (once)
- kubectl: comes with Docker Desktop. Check with `kubectl version --client`.
- eksctl: download eksctl_Windows_amd64.zip from the eksctl GitHub releases page, put eksctl.exe in a folder on your PATH. Check with `eksctl version`.

## 1. Rebuild the API image for Kubernetes (new tag, the Lambda one is untouched)
Extract the zip into mhw-cloud (it adds the k8s folder and replaces api\requirements.txt), then:
```
aws ecr get-login-password --region us-east-1 | docker login --username AWS --password-stdin 548185497067.dkr.ecr.us-east-1.amazonaws.com
cd api
docker build --platform linux/amd64 --provenance=false -t 548185497067.dkr.ecr.us-east-1.amazonaws.com/mhw-api:k8s .
docker push 548185497067.dkr.ecr.us-east-1.amazonaws.com/mhw-api:k8s
cd ..
```

## 2. Permissions policy for the pods
```
aws iam create-policy --policy-name mhw-k8s-policy --policy-document file://k8s/iam-policy.json
```

## 3. Create the cluster (15 to 20 minutes; billing starts here)
```
cd k8s
eksctl create cluster -f eksctl-cluster.yaml
kubectl get nodes
```
Expect 2 nodes with status Ready.

## 4. Namespace, settings and the service account
```
kubectl apply -f 00-namespace.yaml
eksctl create iamserviceaccount --name ushma-app --namespace ushma --cluster ushma --region us-east-1 --attach-policy-arn arn:aws:iam::548185497067:policy/mhw-k8s-policy --approve
```

## 5. Deploy the API
```
kubectl apply -f 10-api.yaml
kubectl get pods -n ushma
kubectl get svc ushma-api -n ushma
```
Wait until both pods say Running 1/1. The EXTERNAL-IP column shows a long address
(xxxx.us-east-1.elb.amazonaws.com); it can say <pending> for a minute or two.
Open http://THAT-ADDRESS/app/ (DNS takes 2 to 3 more minutes).

## 6. Deploy the weekly jobs and test them now
```
kubectl apply -f 20-forecast-cronjob.yaml -f 30-alert-cronjob.yaml
kubectl get cronjobs -n ushma
kubectl create job forecast-test --from=cronjob/ushma-forecast -n ushma
kubectl get pods -n ushma -w
```
Press Ctrl+C when the 3 forecast-test pods say Completed. Then:
```
kubectl logs -n ushma -l job-name=forecast-test --tail=5
kubectl create job alert-test --from=cronjob/ushma-alert -n ushma
kubectl logs -n ushma -l job-name=alert-test
```

## 7. Stop the old weekly Lambda schedule (so training does not run twice)
Console > EventBridge > Scheduler > Schedules > the weekly training schedule > Disable.
(The daily refresh stays on.)

## 8. Put CloudFront in front of the cluster
Console > CloudFront > your distribution > Origins > Create origin:
- Origin domain: the load balancer address from step 5
- Protocol: HTTP only, port 80
Then Behaviors > Default > Edit > choose the new origin > Save. Wait for Deployed.
Keep the Lambda origin: you can switch back at any time.

## 9. Optional: autoscaling and screenshots for the report
```
kubectl apply -f https://github.com/kubernetes-sigs/metrics-server/releases/latest/download/components.yaml
kubectl get hpa -n ushma
kubectl get nodes,pods,svc,cronjobs,jobs -n ushma -o wide
```

## Cost (us-east-1, on demand, approximate list prices: check the AWS pricing pages)
| Item | Per hour | Per day |
|---|---|---|
| EKS control plane | 0.100 | 2.40 |
| 2 x t3.large nodes (0.0832 each) | 0.166 | 3.99 |
| 2 x 20 GB disks | 0.004 | 0.11 |
| Load balancer (classic) | 0.025 + data | 0.60 |
| Public IPv4 addresses (about 4 x 0.005) | 0.020 | 0.48 |
| **Total** | **about 0.32** | **about 7.60** |
Five days is roughly 38 USD. The cluster is the only expensive part.
Lambda, Step Functions, S3, DynamoDB, SNS and CloudFront stay at a few cents a day.

## Turn it off (do this the same day you finish)
```
kubectl delete svc ushma-api -n ushma
eksctl delete cluster -f eksctl-cluster.yaml
```
Delete the service first so the load balancer is removed. Then check the console:
EC2 > Load Balancers and EC2 > Instances should both be empty.
To pause without deleting: `eksctl scale nodegroup --cluster ushma --name workers --nodes 0 --nodes-min 0`
(saves the 0.17/hour for nodes; the 0.10/hour control plane keeps running).
