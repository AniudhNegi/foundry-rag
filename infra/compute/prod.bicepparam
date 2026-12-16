using './main.bicep'

param environment = 'prod'
param deployApproved = false
param location = ''
param namePrefix = 'offline-prod'
param registryName = 'offlineregistry'
param storageName = 'offlinestorage'
param vaultName = 'offlinevault'
param registrySku = ''
param storageSku = ''
param vaultSku = ''
param functionPlanSku = {}
param functionRuntime = {}
param functionScale = {}
param network = {}
param workloads = []
param job = {}
